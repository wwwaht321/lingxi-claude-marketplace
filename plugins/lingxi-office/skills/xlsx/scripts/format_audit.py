"""自动检查 XLSX 单元格的存储类型与显示格式。

该模块不要求格式计划：只在表头、实际值和 number_format 形成足够强的证据时
报告错误；证据不足时返回 warning/unresolved，避免把普通数字误判为日期或百分比。
"""

from __future__ import annotations

from datetime import date, datetime
import math
import re
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.styles.numbers import is_date_format
from openpyxl.worksheet.formula import ArrayFormula


_DATE_HEADER_RE = re.compile(r"日期|时间|date|datetime|开始日|结束日|截止日|起始日", re.I)
_PERCENT_HEADER_RE = re.compile(r"百分比|百分率|占比|比例|份额|市占率|增长率|增速|同比|环比|cagr", re.I)
_POINT_HEADER_RE = re.compile(r"百分点|percentage\s*points?|\bpp\b", re.I)
_CURRENCY_HEADER_RE = re.compile(r"金额|货币|收入|销售额|成本|价格|单价|currency|revenue|amount|price", re.I)
_NUMBER_HEADER_RE = re.compile(r"数量|件数|销量|工期|天数|数量|qty|quantity|volume", re.I)
_DATE_TEXT_RE = re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:\s|$)")
_CURRENCY_TOKEN_RE = re.compile(r"(?:[$¥€£]|\b(?:USD|CNY|RMB|EUR|GBP|JPY)\b)", re.I)
_DATE_SERIAL_MIN = 32874  # 1990-01-01, Excel 1900 date system
_DATE_SERIAL_MAX = 73415  # 2100-12-31
_MIN_CANDIDATES = 2
_CANDIDATE_RATIO = 0.8


def formula_text(value: Any) -> str | None:
    """返回普通公式或 ArrayFormula 的公式文本。"""
    if isinstance(value, ArrayFormula):
        return value.text or None
    if isinstance(value, str) and value.startswith("="):
        return value
    return None


def audit_formats(filename: str | Path) -> dict[str, Any]:
    """自动扫描工作簿的日期、数值、百分比、百分点和货币格式。"""
    path = Path(filename)
    workbook = load_workbook(path, data_only=False, keep_vba=path.suffix.lower() == ".xlsm")
    cached = load_workbook(path, data_only=True, keep_vba=path.suffix.lower() == ".xlsm")
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []

    try:
        for ws in workbook.worksheets:
            values_ws = cached[ws.title]
            for column in range(1, ws.max_column + 1):
                _scan_column(
                    ws,
                    values_ws,
                    column,
                    errors=errors,
                    warnings=warnings,
                    unresolved=unresolved,
                )
    finally:
        workbook.close()
        cached.close()

    if errors:
        status = "errors_found"
    elif warnings:
        status = "warnings_found"
    else:
        status = "success"
    return {
        "status": status,
        "total_errors": len(errors),
        "total_warnings": len(warnings),
        "total_unresolved": len(unresolved),
        "errors": _compress_findings(errors),
        "warnings": _compress_findings(warnings),
        "unresolved": _compress_findings(unresolved),
        # audit 使用逐单元格证据做自己的 warning 聚合；不作为对外格式结果展示。
        "_raw_errors": errors,
        "_raw_warnings": warnings,
        "_raw_unresolved": unresolved,
    }


def _compress_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按类型、Sheet、列和消息合并连续单元格，压缩审计输出。"""
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for finding in findings:
        cell = str(finding.get("cell") or "")
        sheet, _, coordinate = cell.partition("!")
        column = re.match(r"[A-Z]+", coordinate or "")
        key = (
            finding.get("type"),
            sheet or finding.get("sheet"),
            column.group(0) if column else finding.get("column"),
            finding.get("message"),
            finding.get("related_check"),
        )
        groups.setdefault(key, []).append(finding)

    compressed = []
    for findings_in_group in groups.values():
        first = findings_in_group[0]
        coordinates = [
            str(item.get("cell") or "").partition("!")[2]
            for item in findings_in_group
            if item.get("cell")
        ]
        ranges = _compress_coordinates(coordinates)
        item = {
            key: value
            for key, value in first.items()
            if key not in {"cell", "value"}
        }
        item["range"] = ranges[0] if len(ranges) == 1 else ranges
        item["count"] = len(findings_in_group)
        item["sample_cells"] = [
            f"{first.get('sheet') or str(first.get('cell', '')).partition('!')[0]}!{coordinate}"
            for coordinate in coordinates[:5]
        ]
        if "value" in first:
            item["sample_values"] = [entry.get("value") for entry in findings_in_group[:5]]
        compressed.append(item)
    return compressed


def _compress_coordinates(coordinates: list[str]) -> list[str]:
    if not coordinates:
        return []
    parsed = []
    for coordinate in coordinates:
        match = re.fullmatch(r"([A-Z]+)(\d+)", coordinate)
        if match:
            parsed.append((match.group(1), int(match.group(2))))
    if not parsed:
        return coordinates[:1]
    grouped = []
    start_col, start_row = parsed[0]
    previous_col, previous_row = parsed[0]
    for current_col, current_row in parsed[1:]:
        if current_col == previous_col and current_row == previous_row + 1:
            previous_row = current_row
            continue
        grouped.append(_range_text(start_col, start_row, previous_col, previous_row))
        start_col, start_row = current_col, current_row
        previous_col, previous_row = current_col, current_row
    grouped.append(_range_text(start_col, start_row, previous_col, previous_row))
    return grouped


def _range_text(start_col, start_row, end_col, end_row):
    return f"{start_col}{start_row}" if start_col == end_col and start_row == end_row else f"{start_col}{start_row}:{end_col}{end_row}"


def _scan_column(ws, values_ws, column: int, *, errors, warnings, unresolved) -> None:
    header_cell = _find_header(ws, column)
    header = str(header_cell.value).strip() if header_cell else ""
    start_row = (header_cell.row + 1) if header_cell else 1
    cells = [ws.cell(row, column) for row in range(start_row, ws.max_row + 1)]
    cells = [cell for cell in cells if _nonempty(cell.value)]
    if not cells:
        return

    date_signal = bool(_DATE_HEADER_RE.search(header))
    percent_signal = bool(_PERCENT_HEADER_RE.search(header))
    point_signal = bool(_POINT_HEADER_RE.search(header))
    currency_signal = bool(_CURRENCY_HEADER_RE.search(header))
    number_signal = bool(_NUMBER_HEADER_RE.search(header))

    _scan_dates(ws, values_ws, cells, header, date_signal, errors, warnings, unresolved)
    _scan_percentages(ws, values_ws, cells, header, percent_signal, errors, warnings, unresolved)
    _scan_points(ws, values_ws, cells, header, point_signal, errors, warnings, unresolved)
    _scan_currency(ws, values_ws, cells, header, currency_signal, errors, warnings, unresolved)
    _scan_numbers(ws, values_ws, cells, header, number_signal, warnings)


def _find_header(ws, column: int):
    # 标题/说明通常在前几行合并或只占 A 列；优先选择非空单元格最多的
    # 表头带，避免把长说明当成每一列的业务表头。
    candidates = []
    for row in range(1, min(ws.max_row, 5) + 1):
        values = [ws.cell(row, col).value for col in range(1, ws.max_column + 1)]
        count = sum(_nonempty(value) and not formula_text(value) for value in values)
        if count:
            candidates.append((count, row))
    if candidates:
        _, header_row = max(candidates, key=lambda item: (item[0], -item[1]))
        value = ws.cell(header_row, column).value
        if isinstance(value, str) and value.strip() and not formula_text(value):
            return ws.cell(header_row, column)
    return None


def _scan_dates(ws, values_ws, cells, header, header_signal, errors, warnings, unresolved):
    date_texts = []
    serials = []
    typed_dates = []
    incompatible = []
    for cell in cells:
        value = cell.value
        cached = values_ws[cell.coordinate].value
        candidate = cached if formula_text(value) else value
        if isinstance(candidate, (datetime, date)):
            typed_dates.append(cell)
        elif isinstance(candidate, str) and _valid_date_text(candidate):
            date_texts.append(cell)
        elif _is_date_serial(candidate):
            serials.append(cell)
        elif header_signal:
            incompatible.append(cell)

    nonempty_count = len(cells)
    serial_ratio = len(serials) / nonempty_count if nonempty_count else 0
    strong_serial_column = header_signal and (
        (len(serials) >= _MIN_CANDIDATES and serial_ratio >= _CANDIDATE_RATIO)
        or (len(serials) == 1 and nonempty_count == 1)
    )
    date_column = bool(typed_dates or date_texts or strong_serial_column)
    if not date_column:
        if header_signal and incompatible:
            unresolved.append({
                "sheet": ws.title,
                "column": cell_column(cells[0]),
                "kind": "date",
                "reason": "date header exists but values are not date-like",
            })
        return

    for cell in date_texts:
        if header_signal or is_date_format(cell.number_format or "General"):
            _finding(errors, "date_storage_text", ws, cell, header, cell.value,
                     "日期值以文本存储，应写入 Excel 日期值")
        else:
            warnings.append(_record("date_text_candidate", ws, cell, header,
                                    "发现日期样式文本，但缺少明确日期字段语义"))
    for cell in typed_dates:
        if not is_date_format(cell.number_format or "General"):
            _finding(errors, "date_format_missing", ws, cell, header, cell.value,
                     "底层值是日期类型，但未设置日期显示格式")
    for cell in serials:
        if not is_date_format(cell.number_format or "General"):
            _finding(errors, "date_format_missing", ws, cell, header, cell.value,
                     "疑似 Excel 日期序列号，但未设置日期显示格式")
    if date_texts and header_signal and len(date_texts) / nonempty_count < _CANDIDATE_RATIO:
        warnings.append(_record("date_mixed_storage", ws, date_texts[0], header,
                                "日期列中存在少量文本日期，列内存储类型不一致"))


def _scan_percentages(ws, values_ws, cells, header, header_signal, errors, warnings, unresolved):
    formatted = [cell for cell in cells if "%" in (cell.number_format or "")]
    numeric = [_numeric_value(cell, values_ws) for cell in cells]
    numeric = [value for value in numeric if value is not None]
    if formatted:
        for cell in cells:
            if "%" in (cell.number_format or "") and _numeric_value(cell, values_ws) is None:
                _record_pending_or_error(
                    ws, values_ws, cell, header, "percentage_storage_non_numeric",
                    "百分比格式应用于非数值单元格", errors, unresolved,
                )
        for cell in formatted:
            if not math.isclose(_format_scale(cell.number_format), 100.0):
                _finding(errors, "percentage_scale_mismatch", ws, cell, header, cell.value,
                         "百分比格式缩放倍率不是 100")
    elif header_signal and len(numeric) >= _MIN_CANDIDATES and len(numeric) / len(cells) >= _CANDIDATE_RATIO:
        warnings.append(_record("percentage_format_missing", ws, cells[0], header,
                                "百分比语义列未使用 % 显示格式"))


def _scan_points(ws, values_ws, cells, header, header_signal, errors, warnings, unresolved):
    token_cells = [cell for cell in cells if "pp" in (cell.number_format or "").casefold()]
    numeric = [_numeric_value(cell, values_ws) for cell in cells]
    numeric_count = sum(value is not None for value in numeric)
    if header_signal and not token_cells and numeric_count >= _MIN_CANDIDATES:
        warnings.append(_record("percentage_points_format_missing", ws, cells[0], header,
                                "百分点列未使用 pp 显示标记"))
    for cell in token_cells:
        if _numeric_value(cell, values_ws) is None:
            _record_pending_or_error(
                ws, values_ws, cell, header, "percentage_points_storage_non_numeric",
                "百分点格式应用于非数值单元格", errors, unresolved,
            )


def _scan_currency(ws, values_ws, cells, header, header_signal, errors, warnings, unresolved):
    token_cells = [cell for cell in cells if _CURRENCY_TOKEN_RE.search(cell.number_format or "")]
    if token_cells:
        for cell in token_cells:
            if _numeric_value(cell, values_ws) is None:
                _record_pending_or_error(
                    ws, values_ws, cell, header, "currency_storage_non_numeric",
                    "货币格式应用于非数值单元格", errors, unresolved,
                )
    elif header_signal:
        warnings.append(_record("currency_format_unresolved", ws, cells[0], header,
                                "金额语义列未发现明确货币符号或货币代码"))


def _scan_numbers(ws, values_ws, cells, header, header_signal, warnings):
    if not header_signal:
        return
    numeric = [_numeric_value(cell, values_ws) for cell in cells]
    numeric_count = sum(value is not None for value in numeric)
    if numeric_count < _MIN_CANDIDATES or numeric_count / len(cells) < _CANDIDATE_RATIO:
        return
    numeric_text = [cell for cell in cells if isinstance(cell.value, str) and _looks_numeric_text(cell.value)]
    for cell in numeric_text:
        warnings.append(_record("number_storage_text", ws, cell, header,
                                "数值语义列中存在数字字符串"))


def _numeric_value(cell, values_ws):
    value = values_ws[cell.coordinate].value if formula_text(cell.value) else cell.value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(float(value)) else None


def _record_pending_or_error(
    ws, values_ws, cell, header, kind, message, errors, unresolved,
):
    """公式没有缓存时只能判定为 unresolved，不能当作非数值。"""
    if formula_text(cell.value) and values_ws[cell.coordinate].value is None:
        unresolved.append({
            "type": "formula_cache_missing",
            "sheet": ws.title,
            "cell": f"{ws.title}!{cell.coordinate}",
            "header": header,
            "value": cell.value,
            "number_format": cell.number_format or "General",
            "message": "公式没有已保存的数值缓存，无法确认显示值的存储类型",
            "related_check": kind,
        })
        return
    _finding(errors, kind, ws, cell, header, cell.value, message)


def _is_date_serial(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and _DATE_SERIAL_MIN <= float(value) <= _DATE_SERIAL_MAX
    )


def _valid_date_text(value: str) -> bool:
    if not _DATE_TEXT_RE.match(value.strip()):
        return False
    match = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", value.strip())
    if not match:
        return False
    try:
        date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return False
    return True


def _looks_numeric_text(value: str) -> bool:
    try:
        float(value.strip().replace(",", ""))
        return True
    except (TypeError, ValueError):
        return False


def _format_scale(number_format: str) -> float:
    section = str(number_format or "General").split(";", 1)[0]
    unquoted = re.sub(r'"(?:[^" ]|"")*"', "", section)
    percent_count = unquoted.count("%")
    numeric = re.sub(r"\[[^\]]*\]", "", unquoted)
    trailing = re.search(r"[0#?](,+)\s*$", numeric)
    comma_count = len(trailing.group(1)) if trailing else 0
    return (100.0 ** percent_count) / (1000.0 ** comma_count)


def _nonempty(value) -> bool:
    return value is not None and (not isinstance(value, str) or value.strip() != "")


def cell_column(cell) -> str:
    from openpyxl.utils import get_column_letter
    return get_column_letter(cell.column)


def _record(kind, ws, cell, header, message):
    return {
        "type": kind,
        "sheet": ws.title,
        "cell": f"{ws.title}!{cell.coordinate}",
        "header": header,
        "value": cell.value,
        "number_format": cell.number_format or "General",
        "message": message,
    }


def _finding(target, kind, ws, cell, header, value, message):
    target.append(_record(kind, ws, cell, header, message))
