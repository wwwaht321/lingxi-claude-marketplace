"""动态数组公式的技能侧计算与结果物化。

目标是让不支持动态数组的查看器显示计算结果。物化会把公式锚点和溢出区域
替换为普通单元格值，因此源数据变更后需要再次从原始公式工作簿生成。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import datetime as _datetime
import json
import math
import operator
import posixpath
import random
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

from openpyxl import load_workbook
from openpyxl.formula.tokenizer import Tokenizer, TokenizerError
from openpyxl.utils import FORMULAE, get_column_letter
from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries
from openpyxl.utils.datetime import from_excel, to_excel
from openpyxl.worksheet.formula import ArrayFormula

try:
    from .formula_dependencies import array_writeback_dependencies
    from .recalc_files import new_recalc_temp_file
except ImportError:
    from formula_dependencies import array_writeback_dependencies
    from recalc_files import new_recalc_temp_file


# OOXML metadata constants used by the dynamic-array evaluator and its
# read-only WPS compatibility inspection API (see ``read_dynamic_arrays``).
_MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
_PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'
_RICH_REL = 'http://schemas.microsoft.com/office/2017/06/relationships/'
_RICH = 'http://schemas.microsoft.com/office/spreadsheetml/2017/richdata'
_DYNAMIC = 'http://schemas.microsoft.com/office/spreadsheetml/2017/dynamicarray'
_CT = 'http://schemas.openxmlformats.org/package/2006/content-types'


Matrix = list[list[Any]]
_LEGACY_ARRAY_FUNCTIONS = {"ISBLANK", "LEN", "NOT"}
_DYNAMIC_FUNCTIONS = {
    "SEQUENCE", "RANDARRAY", "FILTER", "UNIQUE", "SORT", "SORTBY",
    "TAKE", "DROP", "VSTACK", "HSTACK", "TRANSPOSE", "TEXTSPLIT",
    "TOCOL", "TOROW", "WRAPROWS", "WRAPCOLS", "CHOOSECOLS", "CHOOSEROWS",
    "EXPAND", "MAKEARRAY", "MAP", "REDUCE", "SCAN", "BYROW", "BYCOL",
    "XLOOKUP", "XMATCH", "GROUPBY", "PIVOTBY", "LET", "LAMBDA", "ANCHORARRAY",
    # Recognize newer array-capable functions even when their evaluator is
    # not implemented, so they are reported as unsupported rather than
    # silently treated as ordinary formulas.
    "TEXTBEFORE", "TEXTAFTER", "ARRAYTOTEXT",
} | _LEGACY_ARRAY_FUNCTIONS
_XLFN_FUNCTIONS = (_DYNAMIC_FUNCTIONS - _LEGACY_ARRAY_FUNCTIONS) | {"LAMBDA"}
_DYNAMIC_CALL_RE = re.compile(
    rf"(?<![A-Z0-9_])(?:{'|'.join(sorted(_DYNAMIC_FUNCTIONS))})\s*\(",
)
_ERRORS = {"#CALC!", "#DIV/0!", "#NAME?", "#N/A", "#REF!", "#SPILL!", "#VALUE!"}
_FUNCTION_RE = re.compile(r"^([A-Za-z_.]+)\s*\((.*)\)$", re.DOTALL)
_CELL_RANGE_RE = re.compile(
    r"^(?:(?:'(?:[^']|'')+'|[^!]+)!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?$",
    re.IGNORECASE,
)
_WHOLE_AXIS_RE = re.compile(
    r"^(?:(?:'(?:[^']|'')+'|[^!]+)!)?(?:\$?[A-Z]{1,3}:\$?[A-Z]{1,3}|\$?\d+:\$?\d+)$",
    re.IGNORECASE,
)
_SPILL_MANIFEST = "xl/lingxiDynamicSpills.json"


def _has_structured_table_reference(formula: str, workbook) -> bool:
    """Return whether a formula contains a reference to an Excel Table.

    Structured references are deliberately reported as unsupported by the
    skill-side dynamic evaluator.  Excel/WPS can calculate them, but the
    bundled evaluator cannot safely reproduce their table-expansion rules.
    """
    if not isinstance(formula, str) or "[" not in formula:
        return False
    names = []
    for worksheet in workbook.worksheets:
        for table in list(getattr(worksheet, "tables", {}).values()):
            name = getattr(table, "displayName", None) or getattr(table, "name", None)
            if name:
                names.append(str(name))
    if not names:
        return False
    syntax, _ = _mask_quoted_content(formula)
    # Relative table references omit the table name. External workbook
    # references have a sheet/address suffix after the closing bracket.
    if re.search(r"(?<![\w.])\[(?:[^\[\]]|\[[^\[\]]*\])+\](?![\w.!])", syntax):
        return True
    return any(
        re.search(
            r"(?<![A-Za-z0-9_.])" + re.escape(name) + r"\s*\[",
            syntax,
            flags=re.IGNORECASE,
        )
        for name in names
    )


class DynamicArrayError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class UnsupportedDynamicArray(Exception):
    def __init__(self, reason: str, *, reference: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.reference = reference
        self.dependency: tuple[str, str] | None = None


class PendingDependency(Exception):
    pass


@dataclass(frozen=True)
class SpillRange:
    sheet: str
    anchor: str
    values: Matrix


def is_dynamic_array_formula(value: Any) -> bool:
    """是否需要由本模块计算的公式。"""
    if isinstance(value, ArrayFormula):
        value = value.text
    if not isinstance(value, str) or not value.startswith("="):
        return False
    syntax, _ = _mask_quoted_content(value)
    upper = syntax.upper()
    if "#" in upper or _DYNAMIC_CALL_RE.search(upper):
        return True
    if not re.search(r'\b(?:COUNTIFS?|SUMIFS?)\s*\(', upper):
        return False
    # Match each call boundary rather than treating COUNTIF(...)+COUNTIF(...)
    # as one function whose criteria accidentally include the second range.
    try:
        tokens = Tokenizer(value).items
    except (TokenizerError, ValueError, IndexError):
        return False
    calls = []
    for index, token in enumerate(tokens):
        if token.type == 'FUNC' and token.subtype == 'OPEN':
            calls.append((token.value[:-1].upper().split('.')[-1], index))
        elif token.type == 'FUNC' and token.subtype == 'CLOSE' and calls:
            name, start = calls.pop()
            if name not in {'COUNTIF', 'SUMIF', 'COUNTIFS', 'SUMIFS'}:
                continue
            args = _split_arguments(''.join(item.value for item in tokens[start + 1:index]))
            criteria_start = 2 if name == 'SUMIFS' else 1
            criteria_indexes = (range(criteria_start, len(args), 2)
                                if name in {'COUNTIFS', 'SUMIFS'} else [1])
            for criteria_index in criteria_indexes:
                if criteria_index >= len(args):
                    continue
                # Nested scalar reductions such as MAX(B1:B3) do not make
                # the criterion an array merely because they read a range.
                criteria_tokens = Tokenizer('=' + args[criteria_index].strip()).items
                function_depth = 0
                for item in criteria_tokens:
                    if item.type == 'FUNC':
                        function_depth += 1 if item.subtype == 'OPEN' else -1
                    elif function_depth == 0:
                        reference_syntax, _ = _mask_quoted_content(item.value)
                        if (item.type == 'ARRAY' and item.subtype == 'OPEN'
                                or item.type == 'OPERAND' and item.subtype == 'RANGE'
                                and ':' in reference_syntax):
                            return True
    return False


def dynamic_formula_locations(filename: str | Path) -> set[tuple[str, str]]:
    """Include WPS-marked arrays even when their function is not implemented."""
    return {(record["sheet"], record["cell"]) for record in read_dynamic_arrays(filename)
            if record["is_dynamic"] or is_dynamic_array_formula(record["formula"])}


def _withheld_array_caches(workbook, pending, values_by_key):
    failed = {key for key in pending
              if key not in values_by_key or _matrix_error(values_by_key[key]) is not None}
    if not failed:
        return set(), []
    blocked = array_writeback_dependencies(workbook, pending, failed)
    details = [{"location": f"{sheet}!{anchor}", "reason": "array_cache_dependency"}
               for sheet, anchor in sorted(blocked - failed)]
    return blocked, details


def _evaluate_pending_dynamic_arrays(workbook, pending):
    """Evaluate all pending arrays without writing values to the workbook."""
    evaluator = _Evaluator(workbook, pending)
    remaining = dict(pending)
    values_by_key: dict[tuple[str, str], Matrix] = {}
    errors: dict[str, list[str]] = {}
    unsupported: list[dict[str, str]] = []

    while remaining:
        progressed = False
        for key, formula in list(remaining.items()):
            sheet, anchor = key
            try:
                values = evaluator.evaluate(sheet, formula)
            except PendingDependency:
                continue
            except UnsupportedDynamicArray as exc:
                evaluator.unsupported_dependencies[key] = exc
                detail = {"location": f"{sheet}!{anchor}", "reason": exc.reason}
                if exc.reference is not None:
                    detail["reference"] = exc.reference
                if exc.dependency is not None:
                    dependency_sheet, dependency_cell = exc.dependency
                    detail["dependency"] = f"{dependency_sheet}!{dependency_cell}"
                unsupported.append(detail)
                del remaining[key]
                progressed = True
                continue
            except DynamicArrayError as exc:
                values = [[exc.code]]

            values_by_key[key] = values
            evaluator.register_spill(sheet, anchor, values)
            code = _matrix_error(values)
            if code is not None:
                errors.setdefault(code, []).append(f"{sheet}!{anchor}")
            del remaining[key]
            progressed = True

        if progressed:
            continue

        for key in remaining:
            sheet, anchor = key
            values_by_key[key] = [["#REF!"]]
            evaluator.register_spill(sheet, anchor, values_by_key[key])
            errors.setdefault("#REF!", []).append(f"{sheet}!{anchor}")
        break

    return evaluator, values_by_key, errors, unsupported


def _spill_range(anchor: str, values: Matrix) -> str:
    row, column = coordinate_to_tuple(anchor)
    height = len(values)
    width = max((len(item) for item in values), default=0)
    if height < 1 or width < 1:
        return anchor
    end = f"{get_column_letter(column + width - 1)}{row + height - 1}"
    return f"{anchor}:{end}"


def _spill_cells(anchor: str, values: Matrix):
    row, column = coordinate_to_tuple(anchor)
    for row_offset, row_values in enumerate(values):
        for column_offset, _value in enumerate(row_values):
            yield f"{get_column_letter(column + column_offset)}{row + row_offset}"


def _append_spill_conflict(conflicts, detail):
    if detail not in conflicts:
        conflicts.append(detail)


def _compact_blocker_ranges(blockers):
    """Merge exact horizontal runs vertically, without including empty gaps."""
    by_sheet = {}
    for location in blockers:
        sheet, coordinate = location.rsplit("!", 1)
        row, column = coordinate_to_tuple(coordinate)
        by_sheet.setdefault(sheet, {}).setdefault(row, set()).add(column)
    result = []
    for sheet, rows in sorted(by_sheet.items()):
        rectangles = []
        active = {}
        previous_row = None
        for row, columns in sorted(rows.items()):
            spans = []
            for column in sorted(columns):
                if spans and column == spans[-1][1] + 1:
                    spans[-1] = (spans[-1][0], column)
                else:
                    spans.append((column, column))
            next_active = {}
            for left, right in spans:
                rectangle = active.get((left, right)) if previous_row == row - 1 else None
                if rectangle is None:
                    rectangle = [row, left, row, right]
                    rectangles.append(rectangle)
                else:
                    rectangle[2] = row
                next_active[(left, right)] = rectangle
            active = next_active
            previous_row = row
        for top, left, bottom, right in sorted(rectangles):
            first = f"{get_column_letter(left)}{top}"
            last = f"{get_column_letter(right)}{bottom}"
            result.append(f"{sheet}!{first}" + (f":{last}" if first != last else ""))
    return result


def _aggregate_spill_conflicts(conflicts):
    """One public diagnostic per anchor/range/reason; count unique blockers."""
    groups = {}
    for item in conflicts:
        key = (item["location"], item["range"], item["reason"])
        groups.setdefault(key, set()).add(item["blocked_by"])
    return [
        {"location": location, "range": extent, "reason": reason,
         "blocked_by": _compact_blocker_ranges(blockers), "count": len(blockers)}
        for (location, extent, reason), blockers in groups.items()
    ]


def _plan_dynamic_arrays(workbook, pending, values_by_key, owned_spills=None):
    """Return spill ranges and all blockers before any workbook write occurs."""
    plans = []
    cells_by_key: dict[tuple[str, str], set[str]] = {}
    conflicts_by_key: dict[tuple[str, str], list[dict[str, str]]] = {}

    for key, formula in pending.items():
        values = values_by_key.get(key)
        if values is None or _matrix_error(values) is not None:
            continue
        sheet, anchor = key
        plan = {
            "location": f"{sheet}!{anchor}",
            "formula": formula,
            "rows": len(values),
            "columns": max((len(item) for item in values), default=0),
            "range": _spill_range(anchor, values),
        }
        plans.append(plan)
        cells_by_key[key] = set(_spill_cells(anchor, values))

    pending_keys = set(pending)
    owned_spills = owned_spills or {}
    for key, cells in cells_by_key.items():
        sheet, anchor = key
        worksheet = workbook[sheet]
        conflicts = conflicts_by_key.setdefault(key, [])
        for ref in cells:
            if ref == anchor:
                continue
            cell = worksheet[ref]
            if (sheet, ref) in pending_keys:
                _append_spill_conflict(conflicts, {
                    "location": f"{sheet}!{anchor}",
                    "range": _spill_range(anchor, values_by_key[key]),
                    "blocked_by": f"{sheet}!{ref}",
                    "reason": "dynamic_anchor",
                })
            elif cell.value is not None and ref not in owned_spills.get(key, set()):
                _append_spill_conflict(conflicts, {
                    "location": f"{sheet}!{anchor}",
                    "range": _spill_range(anchor, values_by_key[key]),
                    "blocked_by": f"{sheet}!{ref}",
                    "reason": "existing_value",
                })
            for merged in worksheet.merged_cells.ranges:
                if ref in merged:
                    _append_spill_conflict(conflicts, {
                        "location": f"{sheet}!{anchor}",
                        "range": _spill_range(anchor, values_by_key[key]),
                        "blocked_by": f"{sheet}!{ref}",
                        "reason": "merged_cell",
                    })
                    break

    keys = list(cells_by_key)
    for index, left_key in enumerate(keys):
        for right_key in keys[index + 1:]:
            if left_key[0] != right_key[0]:
                continue
            overlap = cells_by_key[left_key] & cells_by_key[right_key]
            if not overlap:
                continue
            left_sheet, left_anchor = left_key
            right_sheet, right_anchor = right_key
            for ref in sorted(overlap):
                _append_spill_conflict(conflicts_by_key.setdefault(left_key, []), {
                    "location": f"{left_sheet}!{left_anchor}",
                    "range": _spill_range(left_anchor, values_by_key[left_key]),
                    "blocked_by": f"{right_sheet}!{right_anchor}",
                    "reason": "spill_overlap",
                })
                _append_spill_conflict(conflicts_by_key.setdefault(right_key, []), {
                    "location": f"{right_sheet}!{right_anchor}",
                    "range": _spill_range(right_anchor, values_by_key[right_key]),
                    "blocked_by": f"{left_sheet}!{left_anchor}",
                    "reason": "spill_overlap",
                })

    conflicts = [item for key in pending for item in conflicts_by_key.get(key, [])]
    return plans, conflicts_by_key, _aggregate_spill_conflicts(conflicts)


def _cache_fingerprint(value: Any) -> str:
    """Compare a cached cell with the value this module previously wrote."""
    if isinstance(value, bool):
        return f"bool:{int(value)}"
    if isinstance(value, (_datetime.datetime, _datetime.date, _datetime.time)):
        value = to_excel(value)
    if isinstance(value, (int, float)):
        return f"number:{format(float(value), '.15g')}"
    if value is None:
        return "empty:"
    return f"text:{value}"


def _read_owned_spills(
    path: Path,
    workbook,
    values_by_key: dict[tuple[str, str], Matrix] | None = None,
) -> dict[tuple[str, str], set[str]]:
    """Read prior spill cells without requiring a custom manifest.

    Older skill-generated files may still contain ``lingxiDynamicSpills.json``;
    read it for compatibility. New files infer unchanged spill cells from the
    ArrayFormula anchor's ``ref``, so no custom part
    needs to be written.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            entries = json.loads(archive.read(_SPILL_MANIFEST))
    except (KeyError, ValueError, zipfile.BadZipFile):
        entries = []
    owned = {}
    for entry in entries:
        sheet, anchor = entry.get("sheet"), entry.get("anchor")
        if sheet not in workbook or not isinstance(anchor, str):
            continue
        worksheet = workbook[sheet]
        anchor_value = worksheet[anchor].value
        if not isinstance(anchor_value, ArrayFormula):
            continue
        if _formula_text(anchor_value) != entry.get("formula"):
            continue
        cells = set()
        for ref, fingerprint in entry.get("cells", {}).items():
            if _cache_fingerprint(worksheet[ref].value) == fingerprint:
                cells.add(ref)
        owned[(sheet, anchor)] = cells
    for (sheet, anchor), _values in (values_by_key or {}).items():
        if sheet not in workbook:
            continue
        anchor_value = workbook[sheet][anchor].value
        if not isinstance(anchor_value, ArrayFormula):
            continue
        key = (sheet, anchor)
        cells = owned.setdefault(key, set())
        previous_ref = getattr(anchor_value, "ref", None)
        if not previous_ref:
            continue
        min_col, min_row, max_col, max_row = range_boundaries(previous_ref)
        for row in range(min_row, max_row + 1):
            for column in range(min_col, max_col + 1):
                ref = f"{get_column_letter(column)}{row}"
                if ref != anchor:
                    cells.add(ref)
    return owned


def materialize_dynamic_arrays(filename: str | Path) -> dict[str, Any]:
    """计算并写入受支持的动态数组公式。

    支持动态数组函数、溢出引用 ``A1#``，以及以动态结果为参数的聚合和四则运算。
    """
    path = Path(filename)
    workbook = load_workbook(path, data_only=False, keep_vba=path.suffix.lower() == ".xlsm")
    locations = dynamic_formula_locations(path)
    pending = {
        (worksheet.title, cell.coordinate): cell.value
        for worksheet in workbook.worksheets
        for row in worksheet.iter_rows()
        for cell in row
        if (worksheet.title, cell.coordinate) in locations
    }
    if not pending:
        workbook.close()
        return {
            "materialized": 0,
            "errors": {},
            "unsupported": [],
            "dynamic_arrays": [],
            "dynamic_array_conflicts": [],
        }

    pending = {key: _formula_text(value) for key, value in pending.items()}
    _evaluator, values_by_key, errors, unsupported = _evaluate_pending_dynamic_arrays(workbook, pending)
    withheld, withheld_details = _withheld_array_caches(workbook, pending, values_by_key)
    owned_spills = _read_owned_spills(path, workbook, values_by_key)
    plans, conflicts_by_key, conflict_details = _plan_dynamic_arrays(
        workbook, pending, values_by_key, owned_spills,
    )
    spill_cache: dict[tuple[str, str], Matrix] = {}
    for key in pending:
        values = values_by_key.get(key)
        if key in withheld or values is None:
            continue
        sheet, anchor = key
        code = _matrix_error(values)
        if code is not None:
            continue
        if conflicts_by_key.get(key):
            errors.setdefault("#SPILL!", []).append(f"{sheet}!{anchor}")
            continue
        spill_cache[key] = values

    workbook.close()
    _inject_dynamic_array_ooxml(
        path, spill_cache, owned_spills=owned_spills, materialize=True,
    )
    return {
        "materialized": len(spill_cache),
        "errors": _error_summary(errors),
        "unsupported": [item["location"] for item in unsupported],
        "unsupported_details": unsupported,
        "withheld_details": withheld_details,
        "dynamic_arrays": plans,
        "dynamic_array_conflicts": conflict_details,
    }


def encode_dynamic_arrays(filename: str | Path) -> dict[str, Any]:
    """计算动态数组并统一写为 ``_xlfn.`` + 固定范围数组公式。

    这是面向支持新函数的 XLSX 查看器（如 Excel 2021/365）的编码方式。
    ``ref`` 根据技能侧计算出的结果矩阵确定；查看器打开文件后仍会重新计算。
    无法解析的公式保留原公式并返回到 ``unsupported``，避免伪造结果范围；
    已有数组公式即使被 openpyxl 保存丢失 ``cm``，也会在此处自动补回。
    溢出冲突使用 WPS 的 ``#VALUE!`` 基础缓存 + rich-error 元数据编码；
    对外报告仍为 ``#SPILL!``，可用 ``read_dynamic_arrays`` 读取真实错误。
    """
    path = Path(filename)
    workbook = load_workbook(path, data_only=False, keep_vba=path.suffix.lower() == ".xlsm")
    locations = dynamic_formula_locations(path)
    pending = {
        (worksheet.title, cell.coordinate): _formula_text(cell.value)
        for worksheet in workbook.worksheets
        for row in worksheet.iter_rows()
        for cell in row
        if (worksheet.title, cell.coordinate) in locations
    }
    if not pending:
        workbook.close()
        return {
            "encoded": 0,
            "encoded_locations": [],
            "errors": {},
            "unsupported": [],
            "dynamic_arrays": [],
            "dynamic_array_conflicts": [],
        }

    _evaluator, values_by_key, errors, unsupported = _evaluate_pending_dynamic_arrays(workbook, pending)
    withheld, withheld_details = _withheld_array_caches(workbook, pending, values_by_key)
    owned_spills = _read_owned_spills(path, workbook, values_by_key)
    plans, conflicts_by_key, conflict_details = _plan_dynamic_arrays(
        workbook, pending, values_by_key, owned_spills,
    )
    # Keep the original array extent when a workbook was round-tripped through
    # openpyxl.  openpyxl preserves ``<f t="array" ref="…">`` but drops the
    # cell metadata marker (``cm="1"``); the ZIP-level repair below needs the
    # extent even when the evaluator cannot recompute that formula.
    marker_refs: dict[tuple[str, str], str] = {}
    for key in pending:
        sheet, anchor = key
        value = workbook[sheet][anchor].value
        ref = getattr(value, "ref", None)
        if ref:
            marker_refs[key] = ref
    for plan in plans:
        location = plan["location"]
        if "!" in location:
            sheet, anchor = location.rsplit("!", 1)
            if (sheet, anchor) not in withheld:
                marker_refs[(sheet, anchor)] = plan["range"]

    encoded: list[str] = []
    spill_cache: dict[tuple[str, str], Matrix] = {}
    error_cache: dict[tuple[str, str], str] = {}
    for key in pending:
        values = values_by_key.get(key)
        if key in withheld or values is None:
            continue
        sheet, anchor = key
        code = _matrix_error(values)
        if code is not None:
            continue
        if conflicts_by_key.get(key):
            errors.setdefault("#SPILL!", []).append(f"{sheet}!{anchor}")
            # Public diagnostics use #SPILL!; the ZIP pass uses WPS rich-error
            # metadata plus a #VALUE! compatibility cache on disk.
            error_cache[key] = "#SPILL!"
            continue
        encoded.append(f"{sheet}!{anchor}")
        spill_cache[key] = values

    workbook.close()
    _inject_dynamic_array_ooxml(
        path,
        spill_cache,
        marker_refs=marker_refs,
        error_cache=error_cache,
        formulas=pending,
        owned_spills=owned_spills,
    )
    return {
        "encoded": len(encoded),
        "encoded_locations": encoded,
        "errors": _error_summary(errors),
        "unsupported": [item["location"] for item in unsupported],
        "unsupported_details": unsupported,
        "withheld_details": withheld_details,
        "dynamic_arrays": plans,
        "dynamic_array_conflicts": conflict_details,
        "dynamic_arrays_repaired": [f"{sheet}!{anchor}" for sheet, anchor in marker_refs],
    }


def _inject_dynamic_array_ooxml(
    path: Path,
    spill_cache: dict[tuple[str, str], Matrix],
    marker_refs: dict[tuple[str, str], str] | None = None,
    error_cache: dict[tuple[str, str], str] | None = None,
    formulas: dict[tuple[str, str], str] | None = None,
    owned_spills: dict[tuple[str, str], set[str]] | None = None,
    materialize: bool = False,
) -> None:
    """Add the OOXML dynamic-array markers required by WPS Web.

    openpyxl can write an ``ArrayFormula`` but does not emit the XLDAPR
    metadata marker.  WPS Web consequently imports it as a legacy CSE array
    (displaying braces) instead of a spilling formula.  This final ZIP-level
    pass keeps the formula at the anchor, adds ``cm``/metadata, and writes
    cached spill values so both web and desktop viewers have a usable snapshot.
    """
    marker_refs = marker_refs or {}
    error_cache = error_cache or {}
    formulas = formulas or {}
    owned_spills = owned_spills or {}
    if not spill_cache and not marker_refs and not error_cache:
        return
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    relns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ET.register_namespace("", main)
    ET.register_namespace("r", relns)
    with zipfile.ZipFile(path, "r") as z:
        files = {n: z.read(n) for n in z.namelist()}
    wb = ET.fromstring(files["xl/workbook.xml"])
    relroot = ET.fromstring(files["xl/_rels/workbook.xml.rels"])
    metadata_writer = _DynamicMetadataWriter(files, relroot) if marker_refs or error_cache else None
    relmap = {x.get("Id"): x.get("Target") for x in relroot}
    sheets = {}
    for s in wb.find(f"{{{main}}}sheets"):
        rid = s.get(f"{{{relns}}}id")
        target = relmap.get(rid, "")
        target = target.lstrip("/")
        sheets[s.get("name")] = target if target.startswith("xl/") else "xl/" + target
    if spill_cache:
        calc_pr = wb.find(f"{{{main}}}calcPr")
        if calc_pr is not None:
            calc_pr.attrib.update(calcMode="auto", fullCalcOnLoad="1", forceFullCalc="1")
            files["xl/workbook.xml"] = ET.tostring(wb, encoding="utf-8", xml_declaration=True)

    touched_sheets = set()
    for (sheet, anchor), matrix in spill_cache.items():
        xp = sheets.get(sheet)
        if not xp or xp not in files:
            continue
        root = ET.fromstring(files[xp])
        sheet_data = root.find(f"{{{main}}}sheetData")
        rows = {int(row.get("r")): row for row in sheet_data if row.get("r")}
        by_ref = {cell.get("r"): cell for cell in root.iter(f"{{{main}}}c")}
        for ref in owned_spills.get((sheet, anchor), set()):
            cell = by_ref.get(ref)
            if cell is not None:
                _clear_spill_cell(cell, main)
        ar, ac = coordinate_to_tuple(anchor)
        for dr, values in enumerate(matrix):
            row_number = ar + dr
            row = rows.get(row_number)
            if row is None:
                row = ET.SubElement(sheet_data, f"{{{main}}}row", r=str(row_number))
                rows[row_number] = row
            for dc, value in enumerate(values):
                ref = f"{get_column_letter(ac + dc)}{row_number}"
                cell = by_ref.get(ref)
                if cell is None:
                    cell = ET.SubElement(row, f"{{{main}}}c", r=ref)
                _clear_spill_cell(cell, main)
                _write_spill_cache(cell, main, value, materialize)
            row[:] = sorted(row, key=lambda node: coordinate_to_tuple(node.get("r"))[1] if node.tag == f"{{{main}}}c" else float("inf"))
        sheet_data[:] = sorted(sheet_data, key=lambda row: int(row.get("r", "0")))
        dimension = root.find(f"{{{main}}}dimension")
        if dimension is not None and dimension.get("ref"):
            left, top, right, bottom = range_boundaries(dimension.get("ref"))
            min_col = get_column_letter(min(left, ac))
            max_col = get_column_letter(max(right, ac + max(map(len, matrix)) - 1))
            min_row = min(top, ar)
            max_row = max(bottom, ar + len(matrix) - 1)
            dimension.set("ref", f"{min_col}{min_row}:{max_col}{max_row}")
        files[xp] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        touched_sheets.add(xp)

    # Restore metadata for every known dynamic-array anchor, including arrays
    # that the evaluator could not recompute.  This is the repair path for a
    # later openpyxl.save(): the formula/ref survive that round-trip, while
    # cm="1" and the XLDAPR part do not.
    for (sheet, anchor), ref in marker_refs.items():
        xp = sheets.get(sheet)
        if not xp or xp not in files:
            continue
        root = ET.fromstring(files[xp])
        by_ref = {c.get("r"): c for c in root.iter(f"{{{main}}}c")}
        c = by_ref.get(anchor)
        if c is None:
            ar, _ac = coordinate_to_tuple(anchor)
            c = ET.Element(f"{{{main}}}c", {"r": anchor})
            row = next(
                (r for r in root.iter(f"{{{main}}}row") if int(r.get("r", "0")) == ar),
                None,
            )
            if row is None:
                row = ET.SubElement(
                    root.find(f"{{{main}}}sheetData"),
                    f"{{{main}}}row",
                    {"r": str(ar)},
                )
            row.append(c)
        error = error_cache.get((sheet, anchor))
        if (sheet, anchor) not in spill_cache and not error and c.get("cm"):
            continue
        c.set("cm", str(metadata_writer.cell_index))
        f = c.find(f"{{{main}}}f")
        if f is None:
            f = ET.Element(f"{{{main}}}f")
            c.insert(0, f)
        f.set("t", "array")
        f.set("ref", ref)
        f.attrib.pop("aca", None)
        formula = formulas.get((sheet, anchor))
        if formula and ((sheet, anchor) in spill_cache or error or not f.text):
            normalized = _normalize_dynamic_formula(formula)
            f.text = normalized[1:] if normalized.startswith("=") else normalized

        if error:
            for child in list(c):
                if child.tag == f"{{{main}}}is":
                    c.remove(child)
            if error == "#SPILL!":
                # Like WPS, a blocked formula owns only its anchor. Keeping
                # the planned range here would let the next run mistake the
                # blocking user data for old spill cache and clear it.
                f.set("ref", anchor)
                row, column = coordinate_to_tuple(anchor)
                _first_col, _first_row, last_col, last_row = range_boundaries(ref)
                metadata_writer.set_spill_error(
                    c, last_row - row, last_col - column,
                )
            else:
                c.attrib.pop("vm", None)
                c.set("t", "e")
                v = c.find(f"{{{main}}}v")
                if v is None:
                    v = ET.SubElement(c, f"{{{main}}}v")
                v.text = error
        files[xp] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        touched_sheets.add(xp)
    if not touched_sheets:
        return
    # openpyxl creates empty ``<row r="…"/>`` nodes when it clears cells
    # around a spill anchor.  WPS 12.0's PDF exporter mislays the entire
    # worksheet when these rows are present, even though they carry no
    # formatting or values.  Remove only rows whose sole attribute is ``r``;
    # rows with height/style metadata remain intact.
    for xp in touched_sheets:
        root = ET.fromstring(files[xp])
        sheet_data = root.find(f"{{{main}}}sheetData")
        if sheet_data is not None:
            for row in list(sheet_data):
                if not list(row) and set(row.attrib) <= {"r"}:
                    sheet_data.remove(row)
        files[xp] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    # Extend XLDAPR/rich-error tables instead of replacing existing metadata.
    obsolete_parts = {_SPILL_MANIFEST}
    if spill_cache:
        for relation in list(relroot):
            if relation.get("Type") == _REL + "calcChain":
                target = relation.get("Target", "")
                if target:
                    obsolete_parts.add(target.lstrip("/") if target.startswith("/") else posixpath.normpath("xl/" + target))
                relroot.remove(relation)
    if metadata_writer is not None:
        metadata_writer.save()
    if metadata_writer is not None or len(obsolete_parts) > 1:
        files["xl/_rels/workbook.xml.rels"] = ET.tostring(relroot, encoding="utf-8", xml_declaration=True)
    ct = ET.fromstring(files["[Content_Types].xml"])
    # Remove the legacy skill-specific manifest if an older output is being
    # re-encoded. Standard Excel/WPS dynamic-array metadata is retained.
    for part in obsolete_parts:
        files.pop(part, None)
    for item in list(ct):
        if item.get("PartName", "").lstrip("/") in obsolete_parts:
            ct.remove(item)
    files["[Content_Types].xml"] = ET.tostring(ct, encoding="utf-8", xml_declaration=True)
    tmp = new_recalc_temp_file(path, prefix="dynamic-", suffix=".xlsx")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in files.items(): z.writestr(n, data)
    tmp.replace(path)


def _formula_text(value: Any) -> str:
    if isinstance(value, ArrayFormula):
        return value.text or ""
    return value


def _clear_spill_cell(cell, namespace: str) -> None:
    for node in list(cell):
        if node.tag in {f"{{{namespace}}}f", f"{{{namespace}}}is", f"{{{namespace}}}v"}:
            cell.remove(node)
    for attr in ("t", "cm", "vm"):
        cell.attrib.pop(attr, None)


def _write_spill_cache(cell, namespace: str, value: Any, materialize: bool) -> None:
    if value is None:
        return
    if isinstance(value, bool):
        cell.set("t", "b")
        cached = str(int(value))
    elif isinstance(value, (_datetime.datetime, _datetime.date, _datetime.time)):
        if materialize:
            cell.set("t", "d")
            cached = value.isoformat()
        else:
            cached = str(to_excel(value))
    elif isinstance(value, (int, float)):
        cached = str(value)
    else:
        cell.set("t", "e" if isinstance(value, str) and value in _ERRORS else "str")
        cached = str(value)
    element = ET.Element(f"{{{namespace}}}v")
    element.text = cached
    cell.insert(0, element)


def _normalize_dynamic_formula(formula: str) -> str:
    formula = formula.strip()
    if not formula.startswith("="):
        formula = f"={formula}"
    syntax, _ = _mask_quoted_content(formula)
    pattern = rf"(?<![A-Za-z0-9_.])(?:{'|'.join(sorted(_XLFN_FUNCTIONS))})(?=\s*\()"
    for match in reversed(list(re.finditer(pattern, syntax, flags=re.IGNORECASE))):
        start, end = match.span()
        formula = formula[:start] + f"_xlfn.{match.group().upper()}" + formula[end:]
    return formula


def _error_summary(errors: dict[str, list[str]]) -> dict[str, dict[str, Any]]:
    return {
        code: {"count": len(locations), "locations": locations[:20]}
        for code, locations in errors.items()
    }


def _spill_conflict(workbook, sheet: str, anchor: str, values: Matrix, pending) -> str | None:
    if not values or not values[0]:
        return "#CALC!"
    anchor_row, anchor_column = coordinate_to_tuple(anchor)
    for row_offset, row_values in enumerate(values):
        for column_offset, _value in enumerate(row_values):
            if row_offset == 0 and column_offset == 0:
                continue
            cell = workbook[sheet].cell(anchor_row + row_offset, anchor_column + column_offset)
            if cell.value is not None or (sheet, cell.coordinate) in pending:
                return "#SPILL!"
    return None


def _matrix_error(values: Matrix) -> str | None:
    # 多单元格数组允许包含逐元素错误（例如 VSTACK/HSTACK/WRAPCOLS
    # 的缺口填充 #N/A）；只有单值错误才代表整个公式失败。
    if len(values) == 1 and len(values[0]) == 1:
        value = values[0][0]
        if isinstance(value, str) and value.upper() in _ERRORS:
            return value.upper()
    return None


class _Evaluator:
    def __init__(self, workbook, pending: dict[tuple[str, str], str]):
        self.workbook = workbook
        self.pending = pending
        self.spills: dict[tuple[str, str], SpillRange] = {}
        self._spill_values: dict[tuple[str, str], Any] = {}
        self.variables: dict[str, Matrix] = {}
        self._formula_cache: dict[tuple[str, str], Matrix] = {}
        self._evaluating_cells: set[tuple[str, str]] = set()
        self.unsupported_dependencies: dict[tuple[str, str], UnsupportedDynamicArray] = {}
        self._previous_spills: dict[str, list[tuple[str, tuple[int, int, int, int]]]] = {}
        for sheet, anchor in pending:
            ref = getattr(workbook[sheet][anchor].value, "ref", None)
            if ref and ":" in ref:
                self._previous_spills.setdefault(sheet, []).append((anchor, range_boundaries(ref)))
        self._rng = random.Random(0)

    def register_spill(self, sheet: str, anchor: str, values: Matrix) -> None:
        """Register both the spill anchor and values addressable by A1 ranges."""
        self.spills[(sheet, anchor)] = SpillRange(sheet, anchor, values)
        anchor_row, anchor_column = coordinate_to_tuple(anchor)
        for row_offset, row_values in enumerate(values):
            for column_offset, value in enumerate(row_values):
                coordinate = (
                    f"{get_column_letter(anchor_column + column_offset)}"
                    f"{anchor_row + row_offset}"
                )
                self._spill_values[(sheet, coordinate)] = value

    def evaluate(self, sheet: str, formula: str) -> Matrix:
        return self._expression(sheet, formula[1:].strip())

    def _expression(self, sheet: str, expression: str) -> Matrix:
        expression = _unwrap(expression.strip())
        if _has_structured_table_reference(expression, self.workbook):
            raise UnsupportedDynamicArray("structured_table_reference")
        # A standalone lambda invocation (``LAMBDA(...)(...)``) is not
        # implemented by the skill evaluator.  Classify it explicitly so
        # callers receive ``dynamic_arrays_unsupported`` instead of a
        # misleading parser ``#NAME?`` result.
        if re.match(r"^(?:_xlfn\.)?LAMBDA\s*\(", expression, re.IGNORECASE):
            raise UnsupportedDynamicArray("LAMBDA")
        comparison = _find_operator(expression, (">=", "<=", "<>", "=", ">", "<"))
        if comparison:
            left, operator_text, right = comparison
            return _apply_binary(
                self._expression(sheet, left),
                self._expression(sheet, right),
                lambda left_value, right_value: _compare_values(
                    left_value,
                    right_value,
                    operator_text,
                ),
            )

        for operators in (("+", "-"), ("*", "/"), ("^",)):
            arithmetic = _find_operator(expression, operators)
            if arithmetic:
                left, operator_text, right = arithmetic
                return _apply_binary(
                    self._expression(sheet, left),
                    self._expression(sheet, right),
                    {
                        "+": operator.add,
                        "-": operator.sub,
                        "*": operator.mul,
                        "/": operator.truediv,
                        "^": operator.pow,
                    }[operator_text],
                )

        concatenation = _find_operator(expression, ("&",))
        if concatenation:
            left, _, right = concatenation
            return _apply_binary(
                self._expression(sheet, left),
                self._expression(sheet, right),
                _concat_values,
            )

        if expression.startswith(("+", "-")):
            return _apply_binary([[0]], self._expression(sheet, expression[1:]),
                                 operator.sub if expression[0] == "-" else operator.add)

        function = _FUNCTION_RE.match(expression)
        if function and _balanced(function.group(2)):
            name = function.group(1).upper().split(".")[-1]
            args = _split_arguments(function.group(2))
            if (function.group(1).upper().startswith("_XLFN.")
                    and name not in _DYNAMIC_FUNCTIONS and name not in FORMULAE):
                raise UnsupportedDynamicArray(name)
            return self._function(sheet, name, args)

        if expression.startswith("{") and expression.endswith("}"):
            return _array_constant(expression)

        if expression.endswith("#"):
            return self._spill_reference(sheet, expression[:-1])
        if _looks_like_reference(expression):
            return self._reference(sheet, expression)
        if _WHOLE_AXIS_RE.fullmatch(expression):
            raise UnsupportedDynamicArray("whole_axis_reference", reference=expression)
        variable = self.variables.get(expression.upper())
        if variable is not None:
            return variable
        return [[_literal(expression)]]

    def _function(self, sheet: str, name: str, args: list[str]) -> Matrix:
        if name == "ANCHORARRAY":
            if len(args) != 1 or not args[0].strip():
                raise DynamicArrayError("#VALUE!")
            reference = args[0].strip()
            if not _CELL_RANGE_RE.fullmatch(reference):
                raise DynamicArrayError("#REF!")
            return self._spill_reference(sheet, reference)
        if name == "SEQUENCE":
            return self._sequence(sheet, args)
        if name == "FILTER":
            return self._filter(sheet, args)
        if name == "UNIQUE":
            return self._unique(sheet, args)
        if name == "SORT":
            return self._sort(sheet, args)
        if name == "RANDARRAY":
            return self._randarray(sheet, args)
        if name == "SORTBY":
            return self._sortby(sheet, args)
        if name == "XLOOKUP":
            return self._xlookup(sheet, args)
        if name == "XMATCH":
            return self._xmatch(sheet, args)
        if name == "INDEX":
            return self._index(sheet, args)
        if name == "GROUPBY":
            return self._groupby(sheet, args)
        if name == "LET":
            return self._let(sheet, args)
        if name in {"TAKE", "DROP"}:
            return self._take_drop(sheet, name, args)
        if name in {"VSTACK", "HSTACK"}:
            return self._stack(sheet, name, args)
        if name == "TRANSPOSE":
            return self._transpose(sheet, args)
        if name == "TEXTSPLIT":
            return self._textsplit(sheet, args)
        if name in {"TOCOL", "TOROW"}:
            return self._to_line(sheet, name, args)
        if name in {"WRAPROWS", "WRAPCOLS"}:
            return self._wrap(sheet, name, args)
        if name in {"CHOOSECOLS", "CHOOSEROWS"}:
            return self._choose(sheet, name, args)
        if name == "EXPAND":
            return self._expand(sheet, args)
        if name == "MAKEARRAY":
            return self._makearray(sheet, args)
        if name in {"MAP", "REDUCE", "SCAN", "BYROW", "BYCOL"}:
            return self._higher_order(sheet, name, args)
        if name == "SUM":
            return [[_clean_number(sum(self._numeric_values(sheet, args)))]]
        if name in {"MAX", "AVERAGE"}:
            numbers = self._numeric_values(sheet, args)
            if name == "MAX":
                return [[_clean_number(max(numbers, default=0))]]
            if not numbers:
                raise DynamicArrayError("#DIV/0!")
            return [[_clean_number(sum(numbers) / len(numbers))]]
        if name == "TEXTJOIN":
            return self._textjoin(sheet, args)
        if name == "SEARCH":
            return self._search(sheet, args)
        if name == "DATE":
            return self._date(sheet, args)
        if name == "MOD":
            if len(args) != 2:
                raise DynamicArrayError("#VALUE!")
            return _apply_binary(
                self._argument(sheet, args, 0),
                self._argument(sheet, args, 1),
                operator.mod,
            )
        if name == "ROUND":
            if len(args) != 2:
                raise DynamicArrayError("#VALUE!")
            return _apply_binary(
                self._argument(sheet, args, 0),
                self._argument(sheet, args, 1),
                _round_value,
            )
        if name == "IF":
            if not 2 <= len(args) <= 3:
                raise DynamicArrayError("#VALUE!")
            return _apply_ternary(
                self._argument(sheet, args, 0),
                self._argument(sheet, args, 1),
                self._argument(sheet, args, 2) if len(args) == 3 else [[False]],
                _if_value,
            )
        if name == "TEXT":
            if len(args) != 2:
                raise DynamicArrayError("#VALUE!")
            return _apply_binary(
                self._argument(sheet, args, 0),
                self._argument(sheet, args, 1),
                _format_text,
            )
        if name == "ISBLANK":
            if len(args) != 1:
                raise DynamicArrayError("#VALUE!")
            return [
                [value is None for value in row]
                for row in self._argument(sheet, args, 0)
            ]
        if name == "LEN":
            if len(args) != 1:
                raise DynamicArrayError("#VALUE!")
            return [
                [_length_value(value) for value in row]
                for row in self._argument(sheet, args, 0)
            ]
        if name == "NOT":
            if len(args) != 1:
                raise DynamicArrayError("#VALUE!")
            return [
                [_not_value(value) for value in row]
                for row in self._argument(sheet, args, 0)
            ]
        if name == "COUNTIF":
            return self._countif(sheet, args)
        if name == "SUMIF":
            return self._sumif(sheet, args)
        if name == "COUNTIFS":
            return self._countifs(sheet, args)
        if name == "SUMIFS":
            return self._sumifs(sheet, args)
        if name == "COUNTA":
            values = self._argument(sheet, args, 0)
            return [[sum(value not in (None, "") for value in _flatten(values))]]
        if name in _DYNAMIC_FUNCTIONS or name in FORMULAE:
            raise UnsupportedDynamicArray(name)
        raise DynamicArrayError("#NAME?")

    def _numeric_values(self, sheet: str, args: list[str]) -> list[float]:
        """Collect numeric arguments while propagating formula errors."""
        numbers: list[float] = []
        for index in range(len(args)):
            values = self._argument(sheet, args, index)
            for value in _flatten(values):
                if value is None or value == "":
                    continue
                if _is_error(value):
                    raise DynamicArrayError(value)
                if isinstance(value, bool):
                    numbers.append(1.0 if value else 0.0)
                    continue
                try:
                    numbers.append(float(value))
                except (TypeError, ValueError):
                    # Text in a referenced array is ignored, matching the
                    # common MAX/AVERAGE/SUM range behavior.
                    continue
        return numbers

    def _countif(self, sheet: str, args: list[str]) -> Matrix:
        if len(args) != 2:
            raise DynamicArrayError("#VALUE!")
        criteria_range = self._argument(sheet, args, 0)
        criteria = self._argument(sheet, args, 1)
        source = list(_flatten(criteria_range))
        counts = [sum(_criteria_match(value, item) for value in source) for item in _flatten(criteria)]
        return _reshape_like(counts, criteria)

    def _sumif(self, sheet: str, args: list[str]) -> Matrix:
        if not 2 <= len(args) <= 3:
            raise DynamicArrayError("#VALUE!")
        criteria_range = self._argument(sheet, args, 0)
        criteria = self._argument(sheet, args, 1)
        sum_range = self._argument(sheet, args, 2) if len(args) == 3 else criteria_range
        source = list(_flatten(criteria_range))
        values = list(_flatten(sum_range))
        if len(source) != len(values):
            raise DynamicArrayError("#VALUE!")
        totals = []
        for item in _flatten(criteria):
            total = 0.0
            for candidate, value in zip(source, values):
                if not _criteria_match(candidate, item):
                    continue
                if _is_error(value):
                    raise DynamicArrayError(value)
                try:
                    total += float(value)
                except (TypeError, ValueError):
                    continue
            totals.append(_clean_number(total))
        return _reshape_like(totals, criteria)

    def _criteria_array_result(
        self,
        sheet: str,
        args: list[str],
        sum_mode: bool,
    ) -> Matrix:
        """Evaluate COUNTIFS/SUMIFS with scalar or array criteria."""
        minimum = 3 if sum_mode else 2
        if len(args) < minimum or (len(args) - (1 if sum_mode else 0)) % 2:
            raise DynamicArrayError("#VALUE!")
        offset = 1 if sum_mode else 0
        sum_values = self._argument(sheet, args, 0) if sum_mode else None
        ranges = []
        criteria_values = []
        for index in range(offset, len(args), 2):
            source = list(_flatten(self._argument(sheet, args, index)))
            ranges.append(source)
            criteria_values.append(self._argument(sheet, args, index + 1))
        lengths = {len(source) for source in ranges}
        if len(lengths) != 1:
            raise DynamicArrayError("#VALUE!")
        result_shape = _broadcast_shape(criteria_values)
        output = []
        for row in range(result_shape[0]):
            output_row = []
            for column in range(result_shape[1]):
                selected = [
                    _matrix_at(criteria, row, column, result_shape)
                    for criteria in criteria_values
                ]
                total = 0.0
                for item_index in range(len(ranges[0])):
                    if not all(_criteria_match(ranges[i][item_index], selected[i])
                               for i in range(len(ranges))):
                        continue
                    if sum_mode:
                        value = list(_flatten(sum_values))[item_index]
                        if _is_error(value):
                            raise DynamicArrayError(value)
                        try:
                            total += float(value)
                        except (TypeError, ValueError):
                            pass
                    else:
                        total += 1
                output_row.append(_clean_number(total))
            output.append(output_row)
        return output

    def _countifs(self, sheet: str, args: list[str]) -> Matrix:
        return self._criteria_array_result(sheet, args, sum_mode=False)

    def _sumifs(self, sheet: str, args: list[str]) -> Matrix:
        return self._criteria_array_result(sheet, args, sum_mode=True)

    def _textjoin(self, sheet: str, args: list[str]) -> Matrix:
        if len(args) < 3:
            raise DynamicArrayError("#VALUE!")
        delimiter = _scalar(self._argument(sheet, args, 0))
        ignore_empty = _truthy(self._argument(sheet, args, 1))
        parts: list[str] = []
        for index in range(2, len(args)):
            for value in _flatten(self._argument(sheet, args, index)):
                if _is_error(value):
                    raise DynamicArrayError(value)
                if value in (None, "") and ignore_empty:
                    continue
                parts.append(_display_text(value))
        return [[str(delimiter).join(parts)]]

    def _search(self, sheet: str, args: list[str]) -> Matrix:
        if not 2 <= len(args) <= 3:
            raise DynamicArrayError("#VALUE!")
        find_text = self._argument(sheet, args, 0)
        within_text = self._argument(sheet, args, 1)
        start = _integer(self._argument(sheet, args, 2), default=1) if len(args) > 2 else 1
        if start < 1:
            raise DynamicArrayError("#VALUE!")

        def locate(needle: Any, haystack: Any) -> int | str:
            if _is_error(needle):
                return needle
            if _is_error(haystack):
                return haystack
            try:
                position = str(haystack).lower().find(str(needle).lower(), start - 1)
            except (TypeError, ValueError):
                return "#VALUE!"
            return position + 1 if position >= 0 else "#VALUE!"

        return _apply_binary(find_text, within_text, locate)

    def _date(self, sheet: str, args: list[str]) -> Matrix:
        if len(args) != 3:
            raise DynamicArrayError("#VALUE!")
        year = _integer(self._argument(sheet, args, 0))
        month = _integer(self._argument(sheet, args, 1))
        day = _integer(self._argument(sheet, args, 2))
        if 0 <= year <= 1899:
            year += 1900
        if year < 1:
            raise DynamicArrayError("#NUM!")
        # DATE permits month/day overflow, so normalize from January 1.
        month_index = year * 12 + (month - 1)
        normalized_year, normalized_month_index = divmod(month_index, 12)
        normalized_month = normalized_month_index + 1
        try:
            value = _datetime.date(normalized_year, normalized_month, 1) + _datetime.timedelta(days=day - 1)
        except (OverflowError, ValueError):
            raise DynamicArrayError("#NUM!") from None
        return [[to_excel(value)]]

    def _randarray(self, sheet: str, args: list[str]) -> Matrix:
        if not 0 <= len(args) <= 5:
            raise DynamicArrayError("#VALUE!")
        rows = _integer(self._argument(sheet, args, 0), default=1)
        columns = _integer(self._argument(sheet, args, 1), default=1)
        minimum = _number(self._argument(sheet, args, 2), default=0)
        maximum = _number(self._argument(sheet, args, 3), default=1)
        whole = _truthy(self._argument(sheet, args, 4)) if len(args) > 4 else False
        if rows < 1 or columns < 1 or minimum > maximum:
            raise DynamicArrayError("#VALUE!")
        if whole:
            minimum, maximum = math.ceil(minimum), math.floor(maximum)
            if minimum > maximum:
                raise DynamicArrayError("#NUM!")
            return [
                [self._rng.randint(int(minimum), int(maximum)) for _ in range(columns)]
                for _ in range(rows)
            ]
        return [
            [minimum + (maximum - minimum) * self._rng.random() for _ in range(columns)]
            for _ in range(rows)
        ]

    def _sortby(self, sheet: str, args: list[str]) -> Matrix:
        if len(args) < 2 or (len(args) > 2 and len(args) % 2 == 0):
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        rows, columns = len(values), len(values[0])
        order = list(range(rows))
        keys = []
        for index in range(1, len(args), 2):
            by = self._argument(sheet, args, index)
            direction = _integer(self._argument(sheet, args, index + 1), default=1) if index + 1 < len(args) else 1
            if direction not in (-1, 1):
                raise DynamicArrayError("#VALUE!")
            if len(by[0]) == 1:
                flat = [row[0] for row in by]
            elif len(by) == 1:
                flat = by[0]
            else:
                raise DynamicArrayError("#VALUE!")
            if len(flat) != rows:
                raise DynamicArrayError("#VALUE!")
            keys.append((flat, direction))
        for flat, direction in reversed(keys):
            order.sort(key=lambda i: _sort_key(flat[i]), reverse=direction == -1)
        return [values[i][:] for i in order]

    def _xlookup(self, sheet: str, args: list[str]) -> Matrix:
        """Evaluate the common XLOOKUP forms, including an array lookup value."""
        if not 3 <= len(args) <= 6:
            raise DynamicArrayError("#VALUE!")
        lookup_values = self._argument(sheet, args, 0)
        lookup_array = self._argument(sheet, args, 1)
        return_array = self._argument(sheet, args, 2)
        not_found = self._argument(sheet, args, 3) if len(args) > 3 and args[3] else [["#N/A"]]
        match_mode = _integer(self._argument(sheet, args, 4), default=0) if len(args) > 4 and args[4] else 0
        search_mode = _integer(self._argument(sheet, args, 5), default=1) if len(args) > 5 and args[5] else 1
        lookup_vector, lookup_orientation = _one_dimensional(lookup_array)
        if search_mode not in (1, -1, 2, -2) or match_mode not in (-1, 0, 1, 2):
            raise DynamicArrayError("#VALUE!")
        positions = _lookup_positions(
            lookup_values,
            lookup_vector,
            match_mode=match_mode,
            search_mode=search_mode,
        )
        records, return_orientation = _lookup_records(return_array, len(lookup_vector), lookup_orientation)
        results: list[Matrix] = []
        for position in positions:
            if position is None:
                results.append(not_found)
            else:
                results.append(records[position])
        return _combine_lookup_results(results, lookup_values, return_orientation)

    def _xmatch(self, sheet: str, args: list[str]) -> Matrix:
        if not 2 <= len(args) <= 4:
            raise DynamicArrayError("#VALUE!")
        lookup_values = self._argument(sheet, args, 0)
        lookup_vector, _ = _one_dimensional(self._argument(sheet, args, 1))
        match_mode = _integer(self._argument(sheet, args, 2), default=0) if len(args) > 2 and args[2] else 0
        search_mode = _integer(self._argument(sheet, args, 3), default=1) if len(args) > 3 and args[3] else 1
        if search_mode not in (1, -1, 2, -2) or match_mode not in (-1, 0, 1, 2):
            raise DynamicArrayError("#VALUE!")
        positions = _lookup_positions(
            lookup_values,
            lookup_vector,
            match_mode=match_mode,
            search_mode=search_mode,
        )
        return _reshape_like([position + 1 if position is not None else "#N/A" for position in positions], lookup_values)

    def _index(self, sheet: str, args: list[str]) -> Matrix:
        if not 2 <= len(args) <= 3:
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        row_numbers = self._argument(sheet, args, 1)
        column_numbers = self._argument(sheet, args, 2) if len(args) == 3 else None
        rows = len(values)
        columns = len(values[0]) if values else 0
        if not rows or not columns:
            raise DynamicArrayError("#REF!")

        if len(row_numbers) > 1 or len(row_numbers[0]) > 1 or (
            column_numbers is not None
            and (len(column_numbers) > 1 or len(column_numbers[0]) > 1)
        ):
            if column_numbers is None:
                column_numbers = [[1]] if columns == 1 else row_numbers
            shape = _broadcast_shape([row_numbers, column_numbers])
            output = []
            for row in range(shape[0]):
                output_row = []
                for column in range(shape[1]):
                    row_number = _integer([[_matrix_at(row_numbers, row, column, shape)]])
                    column_number = _integer([[_matrix_at(column_numbers, row, column, shape)]])
                    if row_number == 0 or column_number == 0:
                        raise DynamicArrayError("#VALUE!")
                    if not 1 <= row_number <= rows or not 1 <= column_number <= columns:
                        output_row.append("#REF!")
                    else:
                        output_row.append(values[row_number - 1][column_number - 1])
                output.append(output_row)
            return output

        row_number = _integer(row_numbers)
        column_number = _integer(column_numbers) if column_numbers is not None else None

        if column_number is None:
            column_number = 1 if columns == 1 else row_number
            if columns > 1 and row_number != 1:
                raise DynamicArrayError("#VALUE!")
            row_number = 1 if columns > 1 else row_number

        if row_number == 0 and column_number == 0:
            return [row[:] for row in values]
        if row_number == 0:
            if not 1 <= column_number <= columns:
                raise DynamicArrayError("#REF!")
            return [[row[column_number - 1]] for row in values]
        if column_number == 0:
            if not 1 <= row_number <= rows:
                raise DynamicArrayError("#REF!")
            return [values[row_number - 1][:]]
        if not 1 <= row_number <= rows or not 1 <= column_number <= columns:
            raise DynamicArrayError("#REF!")
        return [[values[row_number - 1][column_number - 1]]]

    def _groupby(self, sheet: str, args: list[str]) -> Matrix:
        """Group rows and aggregate value columns.

        This covers the useful GROUPBY(row_fields, values, aggregator) form.
        Header/total/sort options are accepted for compatibility; they do not
        change the result unless a future evaluator adds those layout modes.
        """
        if len(args) < 3:
            raise DynamicArrayError("#VALUE!")
        row_fields = self._argument(sheet, args, 0)
        values = self._argument(sheet, args, 1)
        aggregator = args[2].strip().upper().split(".")[-1]
        if aggregator.startswith("="):
            aggregator = aggregator[1:]
        if aggregator not in {"SUM", "AVERAGE", "MAX", "MIN", "COUNT", "COUNTA", "PRODUCT"}:
            raise DynamicArrayError("#NAME?")
        if len(row_fields) != len(values) or not row_fields:
            raise DynamicArrayError("#VALUE!")

        groups: dict[tuple[Any, ...], list[list[Any]]] = {}
        order: list[tuple[Any, ...]] = []
        for row_index, key_row in enumerate(row_fields):
            key = tuple(key_row)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(values[row_index])

        value_width = len(values[0])
        result: Matrix = []
        for key in order:
            grouped_rows = groups[key]
            aggregate_row = []
            for column in range(value_width):
                column_values = [row[column] for row in grouped_rows]
                aggregate_row.append(_aggregate_values(column_values, aggregator))
            result.append(list(key) + aggregate_row)
        return result

    def _let(self, sheet: str, args: list[str]) -> Matrix:
        if len(args) < 3 or len(args) % 2 == 0:
            raise DynamicArrayError("#VALUE!")
        old_variables = self.variables.copy()
        try:
            for index in range(0, len(args) - 1, 2):
                name = args[index].strip()
                if not _valid_let_name(name):
                    raise DynamicArrayError("#NAME?")
                self.variables[name.upper()] = self._expression(sheet, args[index + 1])
            return self._expression(sheet, args[-1])
        finally:
            self.variables = old_variables

    def _take_drop(self, sheet: str, name: str, args: list[str]) -> Matrix:
        if not 2 <= len(args) <= 3:
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        row_count = 0 if not args[1].strip() else _integer(self._argument(sheet, args, 1))
        col_count = (
            0 if len(args) > 2 and not args[2].strip()
            else _integer(self._argument(sheet, args, 2)) if len(args) > 2 else None
        )
        if name == "TAKE" and (row_count == 0 or col_count == 0):
            raise DynamicArrayError("#CALC!")

        def select_axis(items, count, take):
            if count is None:
                return items
            if count == 0:
                return items
            if take:
                return items[:count] if count > 0 else items[count:]
            return items[count:] if count > 0 else items[:count]

        output = select_axis(values, row_count, name == "TAKE")
        if col_count is not None:
            output = [select_axis(row, col_count, name == "TAKE") for row in output]
        if not output or not output[0]:
            raise DynamicArrayError("#CALC!")
        return output

    def _stack(self, sheet: str, name: str, args: list[str]) -> Matrix:
        if not args:
            raise DynamicArrayError("#VALUE!")
        matrices = [self._argument(sheet, args, i) for i in range(len(args))]
        if name == "VSTACK":
            width = max(len(item[0]) for item in matrices)
            return [row[:] + ["#N/A"] * (width - len(row)) for item in matrices for row in item]
        height = max(len(item) for item in matrices)
        output = []
        for row in range(height):
            line = []
            for item in matrices:
                line.extend(item[row] if row < len(item) else ["#N/A"] * len(item[0]))
            output.append(line)
        return output

    def _transpose(self, sheet: str, args: list[str]) -> Matrix:
        if len(args) != 1:
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        return [list(column) for column in zip(*values)]

    def _textsplit(self, sheet: str, args: list[str]) -> Matrix:
        if not 2 <= len(args) <= 6:
            raise DynamicArrayError("#VALUE!")
        text = _scalar(self._argument(sheet, args, 0))
        col_delimiter = _scalar(self._argument(sheet, args, 1))
        row_delimiter = _scalar(self._argument(sheet, args, 2)) if len(args) > 2 and args[2] else None
        ignore_empty = _truthy(self._argument(sheet, args, 3)) if len(args) > 3 and args[3] else False
        pad = _scalar(self._argument(sheet, args, 5)) if len(args) > 5 and args[5] else "#N/A"
        rows = str(text).split(str(row_delimiter)) if row_delimiter else [str(text)]
        result = []
        for line in rows:
            parts = line.split(str(col_delimiter)) if col_delimiter else [line]
            if ignore_empty:
                parts = [part for part in parts if part != ""]
            result.append(parts)
        width = max(map(len, result), default=0)
        return [row + [pad] * (width - len(row)) for row in result]

    def _to_line(self, sheet: str, name: str, args: list[str]) -> Matrix:
        if not 1 <= len(args) <= 3:
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        ignore = _integer(self._argument(sheet, args, 1), default=0) if len(args) > 1 else 0
        if ignore not in (0, 1, 2, 3):
            raise DynamicArrayError("#VALUE!")
        by_column = _truthy(self._argument(sheet, args, 2)) if len(args) > 2 else False
        rows = list(zip(*values)) if (by_column and values) else values
        flat = [value for row in rows for value in row]
        if ignore in (1, 3):
            flat = [value for value in flat if value not in (None, "")]
        if ignore in (2, 3):
            flat = [value for value in flat if not _is_error(value)]
        return [flat] if name == "TOROW" else [[value] for value in flat]

    def _wrap(self, sheet: str, name: str, args: list[str]) -> Matrix:
        if not 2 <= len(args) <= 3:
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        size = _integer(self._argument(sheet, args, 1))
        pad = _scalar(self._argument(sheet, args, 2)) if len(args) > 2 else "#N/A"
        flat = [v for row in values for v in row]
        if size < 1:
            raise DynamicArrayError("#VALUE!")
        if name == "WRAPROWS":
            return [flat[i:i + size] + [pad] * max(0, size - len(flat[i:i + size])) for i in range(0, len(flat), size)]
        columns = math.ceil(len(flat) / size)
        return [[flat[col * size + row] if col * size + row < len(flat) else pad for col in range(columns)] for row in range(size)]

    def _choose(self, sheet: str, name: str, args: list[str]) -> Matrix:
        if len(args) < 2:
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        indices = [
            _integer([[value]])
            for index in range(1, len(args))
            for value in _flatten(self._argument(sheet, args, index))
        ]
        if any(index == 0 for index in indices):
            raise DynamicArrayError("#VALUE!")
        limit = len(values[0]) if name == "CHOOSECOLS" else len(values)
        selected = [(i - 1 if i > 0 else limit + i) for i in indices]
        if any(i < 0 or i >= limit for i in selected):
            raise DynamicArrayError("#VALUE!")
        return [[row[i] for i in selected] for row in values] if name == "CHOOSECOLS" else [values[i][:] for i in selected]

    def _expand(self, sheet: str, args: list[str]) -> Matrix:
        if not 3 <= len(args) <= 4:
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        rows = _integer(self._argument(sheet, args, 1))
        columns = _integer(self._argument(sheet, args, 2))
        pad = _scalar(self._argument(sheet, args, 3)) if len(args) > 3 else 0
        if rows < 1 or columns < 1 or rows < len(values) or columns < len(values[0]):
            raise DynamicArrayError("#VALUE!")
        return [row[:] + [pad] * (columns - len(row)) for row in values] + [[pad] * columns for _ in range(rows - len(values))]

    def _makearray(self, sheet: str, args: list[str]) -> Matrix:
        if len(args) != 3:
            raise DynamicArrayError("#VALUE!")
        rows = _integer(self._argument(sheet, args, 0))
        columns = _integer(self._argument(sheet, args, 1))
        if rows < 1 or columns < 1:
            raise DynamicArrayError("#VALUE!")
        return [[self._invoke_lambda(sheet, args[2], [row + 1, column + 1]) for column in range(columns)] for row in range(rows)]

    def _higher_order(self, sheet: str, name: str, args: list[str]) -> Matrix:
        if name == "MAP":
            if len(args) < 2:
                raise DynamicArrayError("#VALUE!")
            arrays = [self._argument(sheet, args, i) for i in range(len(args) - 1)]
            if any(not array or not array[0] for array in arrays):
                raise DynamicArrayError("#VALUE!")
            shape = (len(arrays[0]), len(arrays[0][0]))
            if any((len(array), len(array[0])) != shape for array in arrays[1:]):
                raise DynamicArrayError("#VALUE!")
            return [[self._invoke_lambda(sheet, args[-1], [a[r][c] for a in arrays]) for c in range(shape[1])] for r in range(shape[0])]
        if name in {"BYROW", "BYCOL"}:
            if len(args) != 2:
                raise DynamicArrayError("#VALUE!")
            values = self._argument(sheet, args, 0)
            parts = values if name == "BYROW" else [list(column) for column in zip(*values)]
            if name == "BYROW":
                return [[self._invoke_lambda(sheet, args[1], [part])] for part in parts]
            return [[self._invoke_lambda(sheet, args[1], [part]) for part in parts]]
        if len(args) != 3:
            raise DynamicArrayError("#VALUE!")
        accumulator = self._argument(sheet, args, 0)
        values = [v for row in self._argument(sheet, args, 1) for v in row]
        output = []
        for value in values:
            accumulator = [[self._invoke_lambda(sheet, args[2], [_scalar(accumulator), value])]]
            if name == "SCAN":
                output.append(accumulator[0])
        return output if name == "SCAN" else accumulator

    def _invoke_lambda(self, sheet: str, expression: str, values: list[Any]) -> Any:
        match = _FUNCTION_RE.match(expression.strip())
        if not match or match.group(1).upper().split(".")[-1] != "LAMBDA":
            raise DynamicArrayError("#CALC!")
        parts = _split_arguments(match.group(2))
        if len(parts) < 2 or len(values) != len(parts) - 1:
            raise DynamicArrayError("#VALUE!")
        old = self.variables.copy()
        self.variables.update({parts[i].strip().upper(): _as_matrix(values[i]) for i in range(len(values))})
        try:
            return _scalar(self._expression(sheet, parts[-1]))
        finally:
            self.variables = old

    def _sequence(self, sheet: str, args: list[str]) -> Matrix:
        if not 1 <= len(args) <= 4:
            raise DynamicArrayError("#VALUE!")
        rows = _integer(self._argument(sheet, args, 0))
        columns = _integer(self._argument(sheet, args, 1), default=1)
        start = _number(self._argument(sheet, args, 2), default=1)
        step = _number(self._argument(sheet, args, 3), default=1)
        if rows < 1 or columns < 1:
            raise DynamicArrayError("#CALC!")
        return [
            [_clean_number(start + step * (row * columns + column)) for column in range(columns)]
            for row in range(rows)
        ]

    def _filter(self, sheet: str, args: list[str]) -> Matrix:
        if not 2 <= len(args) <= 3:
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        include = self._argument(sheet, args, 1)
        if_empty = self._argument(sheet, args, 2) if len(args) == 3 else [["#CALC!"]]
        rows, columns = len(values), len(values[0])
        include_rows, include_columns = len(include), len(include[0])
        if include_rows == rows and include_columns in (1, columns):
            flags = [_truthy(row[0] if include_columns == 1 else any(row)) for row in include]
            output = [row for row, flag in zip(values, flags) if flag]
        elif include_columns == columns and include_rows in (1, rows):
            flags = [_truthy(value) for value in include[0]]
            output = [[value for value, flag in zip(row, flags) if flag] for row in values]
        else:
            raise DynamicArrayError("#VALUE!")
        return output or if_empty

    def _unique(self, sheet: str, args: list[str]) -> Matrix:
        if not 1 <= len(args) <= 3:
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        by_column = _truthy(self._argument(sheet, args, 1)) if len(args) > 1 else False
        exactly_once = _truthy(self._argument(sheet, args, 2)) if len(args) > 2 else False
        candidates = list(zip(*values)) if by_column else values
        keys = [tuple(_hashable(value) for value in candidate) for candidate in candidates]
        counts = Counter(keys)
        output = [candidate for candidate, key in zip(candidates, keys) if counts[key] == 1 or not exactly_once]
        seen = set()
        output = [candidate for candidate in output if not (tuple(_hashable(v) for v in candidate) in seen or seen.add(tuple(_hashable(v) for v in candidate)))]
        if not output:
            raise DynamicArrayError("#CALC!")
        return [list(row) for row in zip(*output)] if by_column else output

    def _sort(self, sheet: str, args: list[str]) -> Matrix:
        if not 1 <= len(args) <= 4:
            raise DynamicArrayError("#VALUE!")
        values = self._argument(sheet, args, 0)
        index = _integer(self._argument(sheet, args, 1), default=1) - 1
        order = _integer(self._argument(sheet, args, 2), default=1)
        by_column = _truthy(self._argument(sheet, args, 3)) if len(args) > 3 else False
        candidates = list(zip(*values)) if by_column else values
        if index < 0 or index >= (len(candidates[0]) if candidates else 0) or order not in (-1, 1):
            raise DynamicArrayError("#VALUE!")
        output = sorted(candidates, key=lambda row: _sort_key(row[index]), reverse=order == -1)
        return [list(row) for row in zip(*output)] if by_column else output

    def _argument(self, sheet: str, args: list[str], index: int) -> Matrix:
        return self._expression(sheet, args[index]) if index < len(args) and args[index].strip() else [[None]]

    def _spill_reference(self, sheet: str, reference: str) -> Matrix:
        target_sheet, anchor = _reference_parts(sheet, reference)
        spill = self.spills.get((target_sheet, anchor))
        if spill:
            return spill.values
        self._require_spill((target_sheet, anchor))
        raise DynamicArrayError("#REF!")

    def _reference(self, sheet: str, reference: str) -> Matrix:
        target_sheet, bounds = _range_parts(sheet, reference)
        worksheet = self.workbook[target_sheet]
        min_column, min_row, max_column, max_row = bounds
        values: Matrix = []
        for row in worksheet.iter_rows(
            min_row=min_row,
            max_row=max_row,
            min_col=min_column,
            max_col=max_column,
        ):
            output_row = []
            for cell in row:
                output_row.append(self._cell_value(target_sheet, cell))
            values.append(output_row)
        return values

    def _cell_value(self, sheet: str, cell) -> Any:
        """Read a referenced cell, evaluating ordinary formula cells on demand."""
        key = (sheet, cell.coordinate)
        if key in self._spill_values:
            return self._spill_values[key]
        self._require_spill(key)
        for anchor, (left, top, right, bottom) in self._previous_spills.get(sheet, ()):
            if left <= cell.column <= right and top <= cell.row <= bottom:
                owner = (sheet, anchor)
                self._require_spill(owner)
                if error := _matrix_error(self.spills[owner].values):
                    raise DynamicArrayError(error)
                return None
        value = cell.value
        if isinstance(value, ArrayFormula):
            value = value.text or ""
        if not isinstance(value, str) or not value.startswith("="):
            return value
        if key in self._formula_cache:
            return _scalar(self._formula_cache[key])
        if key in self._evaluating_cells:
            raise DynamicArrayError("#REF!")
        self._evaluating_cells.add(key)
        try:
            result = self._expression(sheet, value[1:].strip())
            self._formula_cache[key] = result
            return _scalar(result)
        except UnsupportedDynamicArray as exc:
            if exc.dependency is None:
                exc.dependency = key
            raise
        finally:
            self._evaluating_cells.remove(key)

    def _require_spill(self, key: tuple[str, str]) -> None:
        unsupported = self.unsupported_dependencies.get(key)
        if unsupported is not None:
            reason = UnsupportedDynamicArray(unsupported.reason, reference=unsupported.reference)
            reason.dependency = unsupported.dependency or key
            raise reason
        if key in self.pending and key not in self.spills:
            raise PendingDependency()


def _one_dimensional(values: Matrix) -> tuple[list[Any], str]:
    """Return a row/column range as a flat vector and its orientation."""
    if not values or not values[0]:
        raise DynamicArrayError("#VALUE!")
    if len(values) == 1:
        return list(values[0]), "row"
    if len(values[0]) == 1:
        return [row[0] for row in values], "column"
    raise DynamicArrayError("#VALUE!")


def _lookup_positions(
    lookup_values: Matrix,
    lookup_vector: list[Any],
    *,
    match_mode: int,
    search_mode: int,
) -> list[int | None]:
    values = list(_flatten(lookup_values))
    order = list(range(len(lookup_vector)))
    if search_mode in (-1, -2):
        order.reverse()

    result: list[int | None] = []
    for lookup_value in values:
        exact = next(
            (index for index in order if _lookup_equal(lookup_value, lookup_vector[index], match_mode)),
            None,
        )
        if exact is not None:
            result.append(exact)
            continue
        if match_mode in (-1, 1):
            candidates = []
            for index, candidate in enumerate(lookup_vector):
                try:
                    if match_mode == -1 and candidate <= lookup_value:
                        candidates.append((candidate, index))
                    elif match_mode == 1 and candidate >= lookup_value:
                        candidates.append((candidate, index))
                except TypeError:
                    continue
            if candidates:
                chosen = max(candidates, key=lambda item: _sort_key(item[0])) if match_mode == -1 else min(candidates, key=lambda item: _sort_key(item[0]))
                result.append(chosen[1])
                continue
        result.append(None)
    return result


def _lookup_equal(left: Any, right: Any, match_mode: int) -> bool:
    if _is_error(left) or _is_error(right):
        return left == right
    if match_mode == 2:
        pattern = re.escape(str(left)).replace(r"\*", ".*").replace(r"\?", ".")
        return re.fullmatch(pattern, str(right), flags=re.IGNORECASE) is not None
    if isinstance(left, str) or isinstance(right, str):
        return str(left).casefold() == str(right).casefold()
    return left == right


def _lookup_records(values: Matrix, lookup_length: int, orientation: str) -> tuple[list[Matrix], str]:
    rows, columns = len(values), len(values[0]) if values else 0
    if orientation == "column":
        if rows != lookup_length:
            raise DynamicArrayError("#VALUE!")
        return [[[value for value in row]] for row in values], "row"
    if columns != lookup_length:
        raise DynamicArrayError("#VALUE!")
    # A row-oriented return range is represented as one scalar record per
    # lookup position.  Multi-row return ranges are also accepted by taking
    # the corresponding column, which matches XLOOKUP's horizontal form.
    return [[[values[row][column]] for row in range(rows)] for column in range(columns)], "column"


def _combine_lookup_results(results: list[Matrix], lookup_values: Matrix, return_orientation: str) -> Matrix:
    if not results:
        raise DynamicArrayError("#VALUE!")
    lookup_rows = len(lookup_values)
    lookup_columns = len(lookup_values[0]) if lookup_values else 0
    if len(results) == 1:
        return results[0]
    if lookup_columns == 1:
        if return_orientation == "row":
            return [result[0] for result in results]
        return [[result[row][0] for result in results] for row in range(len(results[0]))]
    if lookup_rows == 1:
        if return_orientation == "column":
            return [[result[0][0] for result in results]]
        return [[value for result in results for value in result[0]]]
    raise DynamicArrayError("#VALUE!")


def _reshape_like(values: list[Any], shape: Matrix) -> Matrix:
    rows = len(shape)
    columns = len(shape[0]) if shape else 0
    if rows == 1:
        return [values[:columns]]
    return [values[index * columns:(index + 1) * columns] for index in range(rows)]


def _aggregate_values(values: list[Any], aggregator: str) -> Any:
    if aggregator == "COUNTA":
        return sum(value not in (None, "") for value in values)
    numeric = []
    for value in values:
        if _is_error(value):
            raise DynamicArrayError(value)
        if value in (None, "") or isinstance(value, bool):
            if isinstance(value, bool):
                numeric.append(1 if value else 0)
            continue
        try:
            numeric.append(float(value))
        except (TypeError, ValueError):
            continue
    if aggregator == "COUNT":
        return len(numeric)
    if not numeric:
        return 0 if aggregator in {"SUM", "PRODUCT"} else "#DIV/0!"
    if aggregator == "SUM":
        return _clean_number(sum(numeric))
    if aggregator == "AVERAGE":
        return _clean_number(sum(numeric) / len(numeric))
    if aggregator == "MAX":
        return _clean_number(max(numeric))
    if aggregator == "MIN":
        return _clean_number(min(numeric))
    if aggregator == "PRODUCT":
        return _clean_number(math.prod(numeric))
    raise DynamicArrayError("#NAME?")


def _unwrap(value: str) -> str:
    while value.startswith("(") and value.endswith(")") and _balanced(value[1:-1]):
        value = value[1:-1].strip()
    return value


def _mask_quoted_content(value: str) -> tuple[str, bool]:
    """Hide strings and sheet names while keeping token offsets unchanged.

    Excel escapes quote characters by doubling them (``""`` or ``''``).
    Masking both kinds prevents sheet-name punctuation from being parsed as
    operators, argument separators or function names.
    """
    masked = list(value)
    quote = None
    index = 0
    while index < len(value):
        char = value[index]
        if quote is not None:
            masked[index] = ' '
            if char == quote:
                if index + 1 < len(value) and value[index + 1] == quote:
                    masked[index + 1] = ' '
                    index += 1
                else:
                    quote = None
        elif char in ('"', "'"):
            quote = char
            masked[index] = ' '
        index += 1
    return ''.join(masked), quote is None


def _balanced(value: str) -> bool:
    syntax, closed = _mask_quoted_content(value)
    if not closed:
        return False
    depth = 0
    for char in syntax:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _split_arguments(value: str) -> list[str]:
    syntax, _ = _mask_quoted_content(value)
    items, start, depth, braces = [], 0, 0, 0
    for index, char in enumerate(syntax):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "{":
            braces += 1
        elif char == "}":
            braces -= 1
        elif char == "," and depth == 0 and braces == 0:
            items.append(value[start:index].strip())
            start = index + 1
    items.append(value[start:].strip())
    return items


def _find_operator(value: str, operators: tuple[str, ...]):
    syntax, _ = _mask_quoted_content(value)
    depth = 0
    for index, char in enumerate(syntax):
        if char == "(":
            depth += 1
            continue
        if char == ")":
            depth -= 1
            continue
        if depth:
            continue
        for candidate in operators:
            if syntax.startswith(candidate, index):
                if candidate in {"+", "-"}:
                    preceding = syntax[:index].rstrip()
                    if not preceding or preceding[-1] in "(,+-*/^&=<>;{":
                        continue
                    if re.search(r"(?:^|[+*/^(, -])\d+(?:\.\d*)?[Ee]$", preceding):
                        continue
                return value[:index].strip(), candidate, value[index + len(candidate):].strip()
    return None


def _looks_like_reference(value: str) -> bool:
    return bool(_CELL_RANGE_RE.fullmatch(value.strip()))


def _reference_parts(current_sheet: str, value: str) -> tuple[str, str]:
    sheet, bounds = _range_parts(current_sheet, value)
    if bounds[0] != bounds[2] or bounds[1] != bounds[3]:
        raise DynamicArrayError("#REF!")
    return sheet, value.rsplit("!", 1)[-1].replace("$", "").upper()


def _range_parts(current_sheet: str, value: str) -> tuple[str, tuple[int, int, int, int]]:
    if "!" in value:
        raw_sheet, cell_range = value.rsplit("!", 1)
        sheet = raw_sheet[1:-1].replace("''", "'") if raw_sheet.startswith("'") and raw_sheet.endswith("'") else raw_sheet
    else:
        sheet, cell_range = current_sheet, value
    return sheet, range_boundaries(cell_range.replace("$", ""))


def _literal(value: str) -> Any:
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        return value[1:-1].replace('""', '"')
    if value.upper() == "TRUE":
        return True
    if value.upper() == "FALSE":
        return False
    if value.upper() in _ERRORS:
        return value.upper()
    try:
        return float(value) if "." in value or "e" in value.lower() else int(value)
    except ValueError:
        raise DynamicArrayError("#NAME?")


def _valid_let_name(value: str) -> bool:
    """Excel-style LET name with Unicode letters, including Chinese names."""
    return bool(re.fullmatch(r"[^\W\d][\w.]*", value, flags=re.UNICODE))


def _array_constant(expression: str) -> Matrix:
    content = expression[1:-1].strip()
    if not content:
        raise DynamicArrayError("#VALUE!")
    syntax, _ = _mask_quoted_content(content)
    rows: list[list[Any]] = []
    start = 0
    for index, char in enumerate(syntax + ";"):
        if char != ";":
            continue
        row_text = content[start:index].strip()
        row_syntax, _ = _mask_quoted_content(row_text)
        items = []
        item_start = 0
        for item_index, item_char in enumerate(row_syntax + ","):
            if item_char == ",":
                token = row_text[item_start:item_index].strip()
                if not token:
                    raise DynamicArrayError("#VALUE!")
                items.append(_literal(token))
                item_start = item_index + 1
        rows.append(items)
        start = index + 1
    width = len(rows[0])
    if any(len(row) != width for row in rows):
        raise DynamicArrayError("#VALUE!")
    return rows


def _criteria_match(value: Any, criteria: Any) -> bool:
    if _is_error(value) or _is_error(criteria):
        return False
    value = _excel_scalar(value)
    criteria = _excel_scalar(criteria)
    if criteria is None:
        return value in (None, "")
    if isinstance(criteria, bool):
        return value is criteria
    if isinstance(criteria, (int, float)) and not isinstance(criteria, bool):
        try:
            return float(value) == float(criteria)
        except (TypeError, ValueError):
            return False

    text = str(criteria)
    match = re.match(r"^(<=|>=|<>|=|<|>)(.*)$", text)
    operator_text, operand_text = (match.groups() if match else ("=", text))
    operand: Any = operand_text
    try:
        operand = float(operand_text) if "." in operand_text else int(operand_text)
    except ValueError:
        pass
    if isinstance(operand, (int, float)) and not isinstance(operand, bool):
        try:
            left = float(value)
        except (TypeError, ValueError):
            return False
        return {
            "=": operator.eq,
            "<>": operator.ne,
            ">": operator.gt,
            ">=": operator.ge,
            "<": operator.lt,
            "<=": operator.le,
        }[operator_text](left, float(operand))

    left_text = "" if value is None else str(value)
    if "*" in str(operand) or "?" in str(operand):
        pattern = re.escape(str(operand)).replace(r"\*", ".*").replace(r"\?", ".")
        matched = re.fullmatch(pattern, left_text, flags=re.IGNORECASE) is not None
        return not matched if operator_text == "<>" else matched
    left_normalized = left_text.casefold()
    right_normalized = str(operand).casefold()
    return {
        "=": operator.eq,
        "<>": operator.ne,
        ">": operator.gt,
        ">=": operator.ge,
        "<": operator.lt,
        "<=": operator.le,
    }[operator_text](left_normalized, right_normalized)


def _compare_values(left: Any, right: Any, operator_text: str) -> bool:
    """Compare scalars using Excel's coercion for referenced blank cells."""
    if left is None and right is None:
        left = right = ""
    elif left is None:
        left = _blank_comparison_value(right)
    elif right is None:
        right = _blank_comparison_value(left)
    return {
        "=": operator.eq,
        "<>": operator.ne,
        ">": operator.gt,
        ">=": operator.ge,
        "<": operator.lt,
        "<=": operator.le,
    }[operator_text](left, right)


def _blank_comparison_value(other: Any) -> Any:
    if isinstance(other, str):
        return ""
    if isinstance(other, (int, float)) and not isinstance(other, bool):
        return 0
    return None


def _length_value(value: Any) -> int | str:
    if _is_error(value):
        return value
    return len(_display_text(value))


def _not_value(value: Any) -> bool | str:
    if _is_error(value):
        return value
    return not _truthy(value)


def _apply_binary(left: Matrix, right: Matrix, operation: Callable[[Any, Any], Any]) -> Matrix:
    left_rows, left_columns = len(left), len(left[0])
    right_rows, right_columns = len(right), len(right[0])
    rows = max(left_rows, right_rows)
    columns = max(left_columns, right_columns)
    if left_rows not in (1, rows) or right_rows not in (1, rows) or left_columns not in (1, columns) or right_columns not in (1, columns):
        raise DynamicArrayError("#VALUE!")
    result: Matrix = []
    for row in range(rows):
        output_row = []
        for column in range(columns):
            a = left[row if left_rows > 1 else 0][column if left_columns > 1 else 0]
            b = right[row if right_rows > 1 else 0][column if right_columns > 1 else 0]
            if _is_error(a):
                output_row.append(a)
            elif _is_error(b):
                output_row.append(b)
            else:
                try:
                    output_row.append(operation(_excel_scalar(a), _excel_scalar(b)))
                except ZeroDivisionError:
                    output_row.append("#DIV/0!")
                except (TypeError, ValueError):
                    output_row.append("#VALUE!")
        result.append(output_row)
    return result


def _apply_ternary(
    first: Matrix,
    second: Matrix,
    third: Matrix,
    operation: Callable[[Any, Any, Any], Any],
) -> Matrix:
    matrices = (first, second, third)
    rows = max(len(matrix) for matrix in matrices)
    columns = max(len(matrix[0]) for matrix in matrices)
    for matrix in matrices:
        if len(matrix) not in (1, rows) or len(matrix[0]) not in (1, columns):
            raise DynamicArrayError("#VALUE!")
    result: Matrix = []
    for row in range(rows):
        output_row = []
        for column in range(columns):
            values = [
                matrix[row if len(matrix) > 1 else 0][column if len(matrix[0]) > 1 else 0]
                for matrix in matrices
            ]
            try:
                output_row.append(operation(*values))
            except DynamicArrayError as exc:
                output_row.append(exc.code)
            except (TypeError, ValueError):
                output_row.append("#VALUE!")
        result.append(output_row)
    return result


def _concat_values(left: Any, right: Any) -> str:
    return _display_text(left) + _display_text(right)


def _round_value(value: Any, digits: Any) -> int | float:
    number = float(value)
    places = int(float(digits))
    if float(digits) != places:
        raise ValueError("round digits must be an integer")
    factor = 10 ** places
    rounded = math.floor(abs(number) * factor + 0.5) / factor
    return _clean_number(-rounded if number < 0 else rounded)


def _if_value(condition: Any, when_true: Any, when_false: Any) -> Any:
    if _is_error(condition):
        return condition
    return when_true if _truthy(condition) else when_false


def _format_text(value: Any, format_code: Any) -> str:
    if _is_error(value) or _is_error(format_code):
        return value if _is_error(value) else format_code
    code = str(format_code)
    if isinstance(value, (_datetime.datetime, _datetime.date)):
        value = to_excel(value)
    number = float(value)
    if "%" in code:
        percent_code = code.split("%", 1)[0]
        decimals = len(percent_code.split(".", 1)[1]) if "." in percent_code else 0
        return f"{number * 100:.{decimals}f}%"
    if any(token in code.lower() for token in ("yyyy", "yy", "mm", "dd")):
        date_value = from_excel(number)
        return date_value.strftime(
            code.replace("yyyy", "%Y").replace("yy", "%y")
            .replace("mm", "%m").replace("dd", "%d")
        )
    if "." in code:
        decimal_part = code.rsplit(".", 1)[1]
        decimals = sum(char in "0#" for char in decimal_part)
    else:
        decimals = 0
    if "0" in code:
        if "," in code:
            return f"{number:,.{decimals}f}"
        return f"{number:.{decimals}f}" if decimals else str(_clean_number(round(number)))
    return _display_text(value)


def _scalar(values: Matrix) -> Any:
    if len(values) != 1 or len(values[0]) != 1:
        raise DynamicArrayError("#VALUE!")
    return values[0][0]


def _as_matrix(value: Any) -> Matrix:
    """把 Lambda 参数规范为矩阵；行/列数组本身保持原形。"""
    if isinstance(value, list) and (not value or isinstance(value[0], list)):
        return value
    if isinstance(value, list):
        return [value]
    return [[value]]


def _number(values: Matrix, default: int | float | None = None) -> float:
    value = _scalar(values)
    if value is None and default is not None:
        return default
    if _is_error(value):
        raise DynamicArrayError(value)
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise DynamicArrayError("#VALUE!") from None
    if not math.isfinite(result):
        raise DynamicArrayError("#VALUE!")
    return result


def _integer(values: Matrix, default: int | None = None) -> int:
    number = _number(values, default)
    if number != int(number):
        raise DynamicArrayError("#VALUE!")
    return int(number)


def _truthy(values: Matrix | Any) -> bool:
    value = _scalar(values) if isinstance(values, list) else values
    if _is_error(value):
        raise DynamicArrayError(value)
    if isinstance(value, str):
        return value.upper() == "TRUE" or (value != "" and value != "0")
    return bool(value)


def _flatten(values: Matrix):
    return (value for row in values for value in row)


def _broadcast_shape(matrices: list[Matrix]) -> tuple[int, int]:
    rows = max((len(matrix) for matrix in matrices), default=1)
    columns = max((len(matrix[0]) for matrix in matrices if matrix), default=1)
    for matrix in matrices:
        if not matrix or len(matrix[0]) == 0:
            raise DynamicArrayError("#VALUE!")
        if len(matrix) not in (1, rows) or len(matrix[0]) not in (1, columns):
            raise DynamicArrayError("#VALUE!")
    return rows, columns


def _matrix_at(matrix: Matrix, row: int, column: int, shape: tuple[int, int]) -> Any:
    matrix_rows, matrix_columns = len(matrix), len(matrix[0])
    return matrix[
        row if matrix_rows > 1 else 0
    ][column if matrix_columns > 1 else 0]


def _is_error(value: Any) -> bool:
    return isinstance(value, str) and value.upper() in _ERRORS


def _hashable(value: Any) -> Any:
    return "" if value is None else value


def _sort_key(value: Any) -> tuple[int, Any]:
    if value is None:
        return (0, "")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (1, value)
    return (2, str(value))


def _clean_number(value: float) -> int | float:
    return int(value) if value == int(value) else value


def _excel_scalar(value: Any) -> Any:
    """Coerce date values to Excel serials for comparisons and arithmetic."""
    if isinstance(value, _datetime.datetime):
        return to_excel(value)
    if isinstance(value, _datetime.date):
        return to_excel(value)
    if isinstance(value, _datetime.time):
        return (
            value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1_000_000
        ) / 86400
    return value


def _display_text(value: Any) -> str:
    """Format a scalar for text functions without turning 1 into ``1.0``."""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(_clean_number(float(value)))
    return "" if value is None else str(value)


# ---------------------------------------------------------------------------
# Dynamic-array I/O and WPS rich-error compatibility
# ---------------------------------------------------------------------------

def _part_path(target):
    return posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'xl/' + target)


def _relationships(root):
    return {item.get('Type'): _part_path(item.get('Target', ''))
            for item in root if item.get('TargetMode') != 'External'}


def _indexed(items, index):
    index = int(index)
    if index < 0 or index >= len(items):
        raise ValueError(f'metadata index out of bounds: {index}')
    return items[index]


def _metadata_record(root, section, index, name):
    if root is None:
        raise ValueError('metadata part is missing')
    block = _indexed(root.findall(f'{{{_MAIN}}}{section}/{{{_MAIN}}}bk'), int(index) - 1)
    types = root.findall(f'{{{_MAIN}}}metadataTypes/{{{_MAIN}}}metadataType')
    for rc in block.findall(f'{{{_MAIN}}}rc'):
        kind = _indexed(types, int(rc.get('t', '0')) - 1).get('name')
        if kind == name:
            future = next((item for item in root.findall(f'{{{_MAIN}}}futureMetadata')
                           if item.get('name') == name), None)
            if future is None:
                raise ValueError(f'{name} futureMetadata is missing')
            return _indexed(list(future), rc.get('v', '-1'))
    return None


def _read_rich_error(archive, paths, metadata, vm):
    block = _metadata_record(metadata, 'valueMetadata', vm, 'XLRICHVALUE')
    if block is None:
        return None
    pointer = block.find(f'.//{{{_RICH}}}rvb')
    if pointer is None:
        raise ValueError('XLRICHVALUE rvb is missing')
    values = ET.fromstring(archive.read(paths[_RICH_REL + 'rdRichValue']))
    structures = ET.fromstring(archive.read(paths[_RICH_REL + 'rdRichValueStructure']))
    record = _indexed(list(values), pointer.get('i', '-1'))
    structure = _indexed(list(structures), record.get('s', '-1'))
    if structure.get('t') != '_error':
        return None
    fields = list(structure)
    if len(fields) != len(record):
        raise ValueError('rich-error field/value count differs')
    return {key.get('n'): int(value.text) for key, value in zip(fields, record)}


def _cached_value(cell, shared_strings):
    value = cell.find(f'{{{_MAIN}}}v')
    text = value.text if value is not None else None
    kind = cell.get('t')
    if kind == 'inlineStr':
        return ''.join(node.text or '' for node in cell.findall(f'.//{{{_MAIN}}}t'))
    if text is None:
        return None
    if kind == 's':
        return _indexed(shared_strings, text)
    if kind == 'b':
        return text == '1'
    if kind in {'str', 'e', 'd'}:
        return text
    return float(text) if any(char in text.lower() for char in '.e') else int(text)


def read_dynamic_arrays(filename: str | Path, *, sheet: str | None = None,
                        cell: str | None = None) -> list[dict]:
    """Inspect dynamic-array formulas and WPS rich errors without saving.

    ``error`` resolves a WPS rich ``#SPILL!`` error while ``raw_error`` keeps
    the basic cache exposed by openpyxl (usually ``#VALUE!``). This function
    only reads the saved XML; it does not calculate or modify the workbook.
    """
    coordinate = cell.replace('$', '').upper() if cell else None
    if coordinate:
        coordinate_to_tuple(coordinate)
    with zipfile.ZipFile(filename) as archive:
        workbook = ET.fromstring(archive.read('xl/workbook.xml'))
        rels = ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))
        paths = _relationships(rels)
        by_id = {item.get('Id'): _part_path(item.get('Target', '')) for item in rels
                 if item.get('TargetMode') != 'External'}
        sheets = workbook.findall(f'{{{_MAIN}}}sheets/{{{_MAIN}}}sheet')
        if sheet is not None and not any(s.get('name') == sheet for s in sheets):
            raise KeyError(f'Worksheet {sheet!r} does not exist')
        metadata = None
        metadata_warning = None
        if _REL + 'sheetMetadata' in paths:
            try:
                metadata = ET.fromstring(archive.read(paths[_REL + 'sheetMetadata']))
            except (KeyError, ET.ParseError) as exc:
                metadata_warning = str(exc)
        shared_strings = []
        if _REL + 'sharedStrings' in paths:
            strings = ET.fromstring(archive.read(paths[_REL + 'sharedStrings']))
            shared_strings = [''.join(t.text or '' for t in item.iter(f'{{{_MAIN}}}t'))
                              for item in strings]
        records = []
        for item in sheets:
            name = item.get('name')
            if sheet is not None and name != sheet:
                continue
            path = by_id[item.get(f'{{{_REL[:-1]}}}id')]
            root = ET.fromstring(archive.read(path))
            cells = root.findall(f'{{{_MAIN}}}sheetData/{{{_MAIN}}}row/{{{_MAIN}}}c')
            for c in cells:
                anchor = c.get('r')
                if coordinate and anchor != coordinate:
                    continue
                f = c.find(f'{{{_MAIN}}}f')
                if f is None:
                    continue
                formula = '=' + (f.text or '')
                if f.get('t') != 'array' and not c.get('cm') and not is_dynamic_array_formula(formula):
                    continue
                value = _cached_value(c, shared_strings)
                raw_error = value if c.get('t') == 'e' else None
                record = {'sheet': name, 'cell': anchor, 'formula': formula,
                          'range': f.get('ref', anchor), 'is_dynamic': False,
                          'cached_value': value, 'raw_error': raw_error, 'error': raw_error}
                warnings = []
                if metadata_warning:
                    warnings.append(metadata_warning)
                if c.get('cm') is not None:
                    try:
                        block = _metadata_record(metadata, 'cellMetadata', c.get('cm'), 'XLDAPR')
                        props = block.find(f'.//{{{_DYNAMIC}}}dynamicArrayProperties') if block is not None else None
                        record['is_dynamic'] = props is not None and props.get('fDynamic') in {'1', 'true'}
                    except (ValueError, TypeError) as exc:
                        warnings.append(str(exc))
                if raw_error and c.get('vm') is not None:
                    try:
                        details = _read_rich_error(archive, paths, metadata, c.get('vm'))
                        if details:
                            record['error_details'] = details
                            if details.get('errorType') == 8:
                                record['error'] = '#SPILL!'
                                if details.get('subType') == 1 and min(details.get('rwOffset', -1), details.get('colOffset', -1)) >= 0:
                                    row, col = coordinate_to_tuple(anchor)
                                    last_row = row + details['rwOffset']
                                    last_col = col + details['colOffset']
                                    if last_row <= 1048576 and last_col <= 16384:
                                        record['spill_range'] = f'{anchor}:{get_column_letter(last_col)}{last_row}'
                                        blockers = []
                                        for other in cells:
                                            ref = other.get('r')
                                            r, col_index = coordinate_to_tuple(ref)
                                            if ref != anchor and row <= r <= last_row and col <= col_index <= last_col:
                                                if other.find(f'{{{_MAIN}}}f') is not None or _cached_value(other, shared_strings) is not None:
                                                    blockers.append(f'{name}!{ref}')
                                        for merged in root.findall(f'{{{_MAIN}}}mergeCells/{{{_MAIN}}}mergeCell'):
                                            c1, r1, c2, r2 = range_boundaries(merged.get('ref'))
                                            if max(row, r1) <= min(last_row, r2) and max(col, c1) <= min(last_col, c2):
                                                blockers.append(f'{name}!{merged.get("ref")}')
                                        if blockers:
                                            record['blockers'] = blockers[:20]
                                            record['blocked_by'] = blockers[0]
                                            record['blocker_count'] = len(blockers)
                    except (KeyError, ValueError, TypeError, ET.ParseError) as exc:
                        warnings.append(str(exc))
                if warnings:
                    record['metadata_warning'] = '; '.join(warnings)
                records.append(record)
        return records


class _DynamicMetadataWriter:
    """Extend existing metadata tables; never renumber unrelated records."""

    def __init__(self, files, relationships):
        self.files = files
        self.relationships = relationships
        self.paths = _relationships(relationships)
        self.path = self._part(_REL + 'sheetMetadata', 'xl/metadata.xml',
                               'application/vnd.openxmlformats-officedocument.spreadsheetml.metadata+xml')
        self.root = ET.fromstring(files[self.path]) if self.path in files else ET.Element(f'{{{_MAIN}}}metadata')
        self.rich_parts = None
        dynamic_type = self._type('XLDAPR', cellMeta='1')
        future = self._table('futureMetadata', name='XLDAPR')
        block = ET.Element(f'{{{_MAIN}}}bk')
        ext = ET.SubElement(ET.SubElement(block, f'{{{_MAIN}}}extLst'), f'{{{_MAIN}}}ext',
                            uri='{bdbb8cdc-fa1e-496e-a857-3c3f30c029c3}')
        ET.SubElement(ext, f'{{{_DYNAMIC}}}dynamicArrayProperties', fDynamic='1', fCollapsed='0')
        index = next((i for i, bk in enumerate(future)
                      if any(p.get('fDynamic') in {'1', 'true'} for p in bk.iter(f'{{{_DYNAMIC}}}dynamicArrayProperties'))), None)
        if index is None:
            index = self._append(future, block)
        self.cell_index = self._reference('cellMetadata', dynamic_type, index) + 1

    def _part(self, kind, default_path, content_type):
        path = self.paths.get(kind)
        if not path:
            path = default_path
            used = {item.get('Id') for item in self.relationships}
            index = 1
            while f'rIdDynamic{index}' in used:
                index += 1
            ET.SubElement(self.relationships, f'{{{_PKG}}}Relationship',
                          Id=f'rIdDynamic{index}', Type=kind,
                          Target=posixpath.relpath(path, 'xl'))
            self.paths[kind] = path
        ct = ET.fromstring(self.files['[Content_Types].xml'])
        if not any(item.get('PartName') == '/' + path for item in ct):
            ET.SubElement(ct, f'{{{_CT}}}Override', PartName='/' + path, ContentType=content_type)
            self.files['[Content_Types].xml'] = ET.tostring(ct, encoding='utf-8', xml_declaration=True)
        return path

    def _table(self, tag, **attrs):
        table = next((item for item in self.root if item.tag == f'{{{_MAIN}}}{tag}'
                      and all(item.get(k) == v for k, v in attrs.items())), None)
        if table is None:
            table = ET.Element(f'{{{_MAIN}}}{tag}', {**attrs, 'count': '0'})
            ranks = {'metadataTypes': 0, 'metadataStrings': 1, 'mdxMetadata': 2,
                     'futureMetadata': 3, 'cellMetadata': 4, 'valueMetadata': 5, 'extLst': 6}
            rank = ranks[tag]
            index = next((i for i, node in enumerate(self.root)
                          if ranks.get(node.tag.split('}')[-1], 6) > rank), len(self.root))
            self.root.insert(index, table)
        return table

    @staticmethod
    def _append(table, element):
        index = len(table)
        table.append(element)
        table.set('count', str(len(table)))
        return index

    def _type(self, name, **attrs):
        table = self._table('metadataTypes')
        for index, item in enumerate(table):
            if item.get('name') == name:
                return index + 1
        properties = {key: '1' for key in ('copy', 'pasteAll', 'pasteValues', 'merge',
                      'splitFirst', 'rowColShift', 'clearFormats', 'clearComments', 'assign', 'coerce')}
        element = ET.Element(f'{{{_MAIN}}}metadataType',
                             dict(name=name, minSupportedVersion='120000', **properties, **attrs))
        return self._append(table, element) + 1

    def _reference(self, section, type_index, value):
        table = self._table(section)
        for index, item in enumerate(table):
            if len(item) == 1 and item[0].get('t') == str(type_index) and item[0].get('v') == str(value):
                return index
        block = ET.Element(f'{{{_MAIN}}}bk')
        ET.SubElement(block, f'{{{_MAIN}}}rc', t=str(type_index), v=str(value))
        return self._append(table, block)

    def set_spill_error(self, cell, row_offset, col_offset):
        if self.rich_parts is None:
            values_path = self._part(_RICH_REL+'rdRichValue', 'xl/richData/rdrichvalue.xml',
                                     'application/vnd.ms-excel.rdrichvalue+xml')
            structure_path = self._part(_RICH_REL+'rdRichValueStructure', 'xl/richData/rdrichvaluestructure.xml',
                                        'application/vnd.ms-excel.rdrichvaluestructure+xml')
            values = ET.fromstring(self.files[values_path]) if values_path in self.files else ET.Element(f'{{{_RICH}}}rvData', count='0')
            structures = ET.fromstring(self.files[structure_path]) if structure_path in self.files else ET.Element(f'{{{_RICH}}}rvStructures', count='0')
            self.rich_parts = (values_path, structure_path, values, structures)
        _, _, values, structures = self.rich_parts
        fields = ['colOffset', 'errorType', 'rwOffset', 'subType']
        structure_index = next((i for i, s in enumerate(structures)
                                if s.get('t') == '_error' and [k.get('n') for k in s] == fields), None)
        if structure_index is None:
            structure = ET.Element(f'{{{_RICH}}}s', t='_error')
            for field in fields:
                ET.SubElement(structure, f'{{{_RICH}}}k', n=field, t='i')
            structure_index = self._append(structures, structure)
        numbers = [str(col_offset), '8', str(row_offset), '1']
        rich_index = next((i for i, rv in enumerate(values)
                           if rv.get('s') == str(structure_index) and [v.text for v in rv] == numbers), None)
        if rich_index is None:
            rv = ET.Element(f'{{{_RICH}}}rv', s=str(structure_index))
            for number in numbers:
                ET.SubElement(rv, f'{{{_RICH}}}v').text = number
            rich_index = self._append(values, rv)
        rich_type = self._type('XLRICHVALUE')
        future = self._table('futureMetadata', name='XLRICHVALUE')
        future_index = next((i for i, bk in enumerate(future)
                             if any(p.get('i') == str(rich_index) for p in bk.iter(f'{{{_RICH}}}rvb'))), None)
        if future_index is None:
            block = ET.Element(f'{{{_MAIN}}}bk')
            ext = ET.SubElement(ET.SubElement(block, f'{{{_MAIN}}}extLst'), f'{{{_MAIN}}}ext',
                                uri='{3e2802c4-a4d2-4d8b-9148-e3be6c30e623}')
            ET.SubElement(ext, f'{{{_RICH}}}rvb', i=str(rich_index))
            future_index = self._append(future, block)
        cell.set('vm', str(self._reference('valueMetadata', rich_type, future_index) + 1))
        cell.set('t', 'e')
        value = cell.find(f'{{{_MAIN}}}v')
        if value is None:
            value = ET.SubElement(cell, f'{{{_MAIN}}}v')
        value.text = '#VALUE!'

    def save(self):
        ET.register_namespace('xda', _DYNAMIC)
        ET.register_namespace('xlrd', _RICH)
        self.files[self.path] = ET.tostring(self.root, encoding='utf-8', xml_declaration=True)
        if self.rich_parts:
            vp, sp, values, structures = self.rich_parts
            self.files[vp] = ET.tostring(values, encoding='utf-8', xml_declaration=True)
            self.files[sp] = ET.tostring(structures, encoding='utf-8', xml_declaration=True)
