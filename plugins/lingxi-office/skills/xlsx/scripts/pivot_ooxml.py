"""Isolated OOXML writer for a small, WPS-oriented pivot-table MVP.

The module owns the pivot parts/relationships only. It first writes a normal
workbook (including a static preview), then injects dynamically generated
``pivotCache``/``pivotTable`` parts into the package. Row, column and value
axes use list-based arguments.
"""

from __future__ import annotations

import re
import posixpath
import tempfile
import zipfile
from collections import OrderedDict
from datetime import date, datetime
from math import prod
from statistics import stdev, variance
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl import load_workbook
from lxml import etree as _LE

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
NS = {"m": MAIN_NS, "r": REL_NS, "pr": PKG_REL_NS, "ct": CT_NS}
_AGG_CAPTION = {"sum": "求和项", "count": "计数项", "count_nums": "数值计数项", "average": "平均值项", "max": "最大值项", "min": "最小值项", "product": "乘积项", "stdev": "标准偏差项", "var": "方差项"}
_AGG_XML = {"sum": "sum", "count": "count", "count_nums": "countNums", "average": "average", "max": "max", "min": "min", "product": "product", "stdev": "stdDev", "var": "var"}
_NUMFMT_IDS = {"0": 1, "0.00": 2, "#,##0": 3, "#,##0.00": 4, "0%": 9, "0.00%": 10}

ET.register_namespace("", MAIN_NS)
ET.register_namespace("r", REL_NS)
ET.register_namespace("pr", PKG_REL_NS)


class PivotError(RuntimeError):
    """Raised when a pivot cannot be built without risking the source file."""


def create_pivot_table(
    path: str | Path,
    *,
    source_sheet: str,
    source_range: str,
    pivot_sheet: str = "透视表",
    pivot_name: str | None = None,
    pivot_location: str = "A5",
    row_fields: list[str] | None = None,
    column_fields: list[str] | None = None,
    value_fields: list[str],
    row_grand: bool = True,
    column_grand: bool = True,
    number_format: str | None = None,
    value_number_formats: list[str] | None = None,
    table_style: str = "PivotStyleLight16",
    page_fields: list[str] | None = None,
    grand_total_name: str = "总计",
    aggregations: list[str] | None = None,
    value_captions: list[str] | None = None,
    row_layout: str = "outline",
    subtotal_location: str = "bottom",
    merge_labels: bool = False,
    page_filters: dict[str, str | list[str]] | None = None,
    sort_by: str | None = None,
    sort_order: str = "descending",
) -> None:
    """Create a static OOXML pivot with optional row/column axes and value fields.

    ``row_fields`` and ``column_fields`` may be empty (or omitted); at least
    one value field is required.

    ``page_filters`` selects one or more items of a page field, e.g.
    ``{"订单状态": "已完成"}``; rows outside the selection are excluded from
    aggregation and the filter is persisted in the pivot XML.

    ``sort_by`` reorders the outer row items by a value field caption
    (``sort_order``: "descending" or "ascending"); the rowItems order and an
    autoSortScope are both written so the layout survives a refresh.

    The workbook is updated in place after validating the full layout footprint.
    """
    if row_layout not in {"compact", "tabular", "outline"}:
        raise PivotError("row_layout must be compact, tabular or outline")
    if subtotal_location not in {"top", "bottom"}:
        raise PivotError("subtotal_location must be top or bottom")
    if not re.fullmatch(r"PivotStyle(?:Light|Medium|Dark)\d{1,2}", table_style):
        raise PivotError("table_style must look like PivotStyleLight16")
    src = Path(path)
    out = src
    if not src.is_file():
        raise FileNotFoundError(src)
    if pivot_name is not None and (not pivot_name or not isinstance(pivot_name, str)):
        raise PivotError("pivot_name must be a non-empty string")
    existing_names = {item["name"] for item in inspect_pivot_tables(src)}
    if pivot_name is None:
        n = 1
        while f"透视表{n}" in existing_names: n += 1
        pivot_name = f"透视表{n}"
    elif pivot_name in existing_names:
        raise PivotError(f"pivot name already exists: {pivot_name}")
    if not re.fullmatch(r"[A-Z]+\d+", pivot_location.upper()):
        raise PivotError("pivot_location must be a cell address such as A3")

    wb = load_workbook(src)
    if source_sheet not in wb.sheetnames:
        raise PivotError(f"source sheet not found: {source_sheet}")
    min_col, min_row, max_col, max_row = _parse_a1_range(source_range)
    # 源数据按 OOXML 缓存值解析（公式列取 <v> 计算值，不依赖 openpyxl data_only），
    # 与 _build_cache_definition / _sync_cache_to_source 保持同一精度口径。
    with zipfile.ZipFile(src) as _z:
        _contents = {_n: _z.read(_n) for _n in _z.namelist()}
    headers, rows = _parse_sheet_range(_contents, source_sheet, source_range)
    if len(headers) < 1:
        raise PivotError("source range must contain at least 1 column")
    if any(h is None for h in headers):
        raise PivotError("source range must have a non-empty header row")
    # No hard column-count floor here: a two-column source (e.g. one dimension
    # + one value) is a fully valid pivot. Any field actually used in an axis
    # or value area is verified to exist below (field not in header_map), so a
    # too-small source simply fails there with a precise message rather than
    # forcing callers to pad columns.
    header_map = {str(h): i for i, h in enumerate(headers)}
    # A pivot may legitimately have only a row axis or only a column axis.
    # Normalize omitted axes to empty lists; the value axis remains required.
    row_fields = [] if row_fields is None else list(row_fields)
    column_fields = [] if column_fields is None else list(column_fields)
    value_fields = [] if value_fields is None else list(value_fields)
    for fields, label in ((row_fields, "row_fields"), (column_fields, "column_fields"), (value_fields, "value_fields")):
        if label == "value_fields" and not fields:
            raise PivotError(f"{label} must be a non-empty list of field names")
        if any(not isinstance(field, str) or not field for field in fields):
            raise PivotError(f"{label} must contain non-empty string field names")
        # value_fields 允许同一源列多次出现（不同聚合，如 sum+avg/max 等，WPS 原生支持），
        # 故对其内部不做去重；row/column/page 仍需去重。
        if label != "value_fields" and len(set(fields)) != len(fields):
            raise PivotError(f"{label} cannot contain duplicates")
    # 跨区域互斥：仅检查 row/column 之间及 value 集合与 row/column 之间；
    # value_fields 内部重复（同列多聚合）是允许的，不计入冲突。
    if set(row_fields) & set(column_fields):
        raise PivotError("the same source field cannot be used in both row and column areas")
    if set(value_fields) & (set(row_fields) | set(column_fields)):
        raise PivotError("the same source field cannot be used in row, column and value areas")
    if aggregations is None:
        aggregations = ["sum"] * len(value_fields)
    else:
        if len(aggregations) == 1:
            aggregations = list(aggregations) * len(value_fields)
        if len(aggregations) != len(value_fields) or any(str(a).lower() not in _AGG_CAPTION for a in aggregations):
            raise PivotError("aggregations must contain one supported function per value field")
        aggregations = [str(a).lower() for a in aggregations]
    if value_captions is not None and len(value_captions) != len(value_fields):
        raise PivotError("value_captions must match value_fields length")
    if value_number_formats is not None and len(value_number_formats) != len(value_fields):
        raise PivotError("value_number_formats must match value_fields length")
    for field in (*row_fields, *column_fields, *value_fields):
        if field not in header_map:
            raise PivotError(f"field not found in source range: {field}")
    if page_fields is not None:
        if not page_fields or any(not isinstance(field, str) or not field for field in page_fields):
            raise PivotError("page_fields must be a non-empty list of field names")
        page_fields = list(page_fields)
        if len(set(page_fields)) != len(page_fields):
            raise PivotError("page_fields cannot contain duplicates")
    else:
        page_fields = []
    for field in page_fields:
        if field not in header_map:
            raise PivotError(f"field not found in source range: {field}")
    if set(page_fields) & {*row_fields, *column_fields, *value_fields}:
        raise PivotError("page fields must differ from row/column/value fields")
    if page_filters is None:
        page_filters = {}
    if not isinstance(page_filters, dict):
        raise PivotError("page_filters must be a dict of {field: value_or_list}")
    for field in page_filters:
        if field not in page_fields:
            raise PivotError(f"page_filters field is not a page field: {field}")
    if sort_order not in {"ascending", "descending"}:
        raise PivotError("sort_order must be ascending or descending")

    _date_cols = _detect_text_date_columns(headers, rows)
    if _date_cols:
        _convert_text_date_columns(wb, source_sheet, headers, rows, _date_cols, source_range)
    # 公式但结果未缓存的列（<v> 空）先用 formulas 库求值填回 rows，
    # 使其能作为真实字段参与聚合与缓存；结果稍后写入 plain 的 <v> 缓存。
    _unc_vals = _resolve_source_formula_cols(_contents, src, source_sheet, source_range, headers, rows)
    result = _aggregate(rows, headers, header_map, row_fields, column_fields, value_fields, aggregations, page_filters=page_filters)
    if sort_by is not None:
        if len(row_fields) != 1:
            raise PivotError("sort_by currently supports a single row field")
        _sort_result_rows(result, value_fields, aggregations, value_captions, sort_by, sort_order)
    effective_row_grand = bool(row_grand and row_fields)
    effective_column_grand = bool(column_grand and column_fields)

    if pivot_sheet in wb.sheetnames:
        pws = wb[pivot_sheet]
    else:
        pws = wb.create_sheet(pivot_sheet)
    # 页字段区（每字段 1 行）+ 1 分隔行位于数据区上方；数据区起始行需足够容纳，
    # 使最后一个页字段与值标题之间始终留 1 行空行。
    from openpyxl.utils.cell import coordinate_from_string
    _lc, _lr = coordinate_from_string(pivot_location.upper())
    pivot_location = f"{_lc}{max(_lr, len(page_fields) + 2)}"
    target_ref = _occupied_pivot_ref(
        _preview_ref(pivot_location, result, row_fields, column_fields, value_fields, effective_row_grand, effective_column_grand),
        page_fields,
    )
    if pivot_sheet == source_sheet and _ranges_overlap(target_ref, source_range):
        raise PivotError(f"pivot location overlaps source range: {source_range}")
    for existing in inspect_pivot_tables(src):
        if existing["sheet"] == pivot_sheet and _ranges_overlap(
            target_ref, _occupied_pivot_ref(existing["location"], existing["page_fields"]),
        ):
            raise PivotError(f"pivot location overlaps existing pivot table: {existing['name']}")
    tc1, tr1, tc2, tr2 = _parse_a1_range(target_ref)
    if any(pws.cell(r, c).value is not None for r in range(tr1, tr2 + 1) for c in range(tc1, tc2 + 1)):
        raise PivotError(f"pivot location contains existing cell content: {target_ref}")
    # 预览直接写到 pivot_location（不再先写 A3 再 move_range，避免同表放置时误动源数据）
    _sc, _sr = _parse_cell_ref(pivot_location)
    _write_preview(pws, result, row_fields, column_fields, value_fields, aggregations, effective_row_grand, effective_column_grand, number_format, value_captions, value_number_formats, grand_total_name, start_row=_sr, start_col=_sc, page_fields=page_fields, page_filters=page_filters)

    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pivot-mvp-") as td:
        plain = Path(td) / "plain.xlsx"
        wb.save(plain)
        if _unc_vals:
            _inject_formula_cached_values(plain, source_sheet, source_range, _unc_vals)
        _inject_pivot_parts(plain, out, source_sheet, source_range,
                            pivot_sheet, row_fields, column_fields, value_fields,
                            headers, rows, result, aggregations, effective_row_grand, effective_column_grand, number_format, value_number_formats, table_style, page_fields, grand_total_name, value_captions, row_layout, subtotal_location, merge_labels, pivot_name, pivot_location, page_filters, sort_by, sort_order)


def validate_pivot_package(path: str | Path) -> dict[str, object]:
    """Run cheap package-level checks without opening or changing the file."""
    p = Path(path)
    with zipfile.ZipFile(p) as z:
        names = set(z.namelist())
        bad = z.testzip()
        pivot_parts = sorted(n for n in names if n.startswith("xl/pivot"))
        required = {"[Content_Types].xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels"}
        missing = sorted(required - names)
        return {
            "ok": bad is None and not missing,
            "bad_entry": bad,
            "missing": missing,
            "pivot_parts": pivot_parts,
        }


def inspect_pivot_tables(path: str | Path, *, pivot_name: str | None = None, pivot_sheet: str | None = None) -> list[dict[str, object]]:
    """Read standard OOXML pivot-table metadata without opening or changing the file.

    Unknown XML attributes/elements are intentionally ignored.  The function
    reports only information represented by the standard pivot table parts and
    works for files not created by this module.
    """
    p = Path(path)
    with zipfile.ZipFile(p) as z:
        contents = {name: z.read(name) for name in z.namelist()}
    return _inspect_pivot_contents(contents, pivot_name=pivot_name, pivot_sheet=pivot_sheet)


def _inspect_pivot_contents(contents, *, pivot_name=None, pivot_sheet=None):
    wb = ET.fromstring(contents["xl/workbook.xml"])
    rels = ET.fromstring(contents["xl/_rels/workbook.xml.rels"])
    rel_targets = {node.get("Id"): node.get("Target", "") for node in rels}
    result = []
    for sheet in wb.find("m:sheets", NS) or ():
        sheet_rel = rel_targets.get(sheet.get(f"{{{REL_NS}}}id"), "")
        sheet_path = _resolve_part("xl/workbook.xml", sheet_rel)
        rel_path = posixpath.dirname(sheet_path) + "/_rels/" + posixpath.basename(sheet_path) + ".rels"
        if rel_path not in contents:
            continue
        sheet_rels = ET.fromstring(contents[rel_path])
        for rel in sheet_rels:
            if rel.get("Type", "").endswith("/pivotTable"):
                table_path = _resolve_part(sheet_path, rel.get("Target", ""))
                if table_path not in contents:
                    continue
                table = ET.fromstring(contents[table_path])
                table_rels_path = posixpath.dirname(table_path) + "/_rels/" + posixpath.basename(table_path) + ".rels"
                cache_fields = []
                source_sheet = None
                source_range = None
                if table_rels_path in contents:
                    table_rels = ET.fromstring(contents[table_rels_path])
                    cache_rel = next((r for r in table_rels if r.get("Type", "").endswith("/pivotCacheDefinition")), None)
                    if cache_rel is not None:
                        cache_path = _resolve_part(table_path, cache_rel.get("Target", ""))
                        if cache_path in contents:
                            cache = ET.fromstring(contents[cache_path])
                            cache_fields = [f.get("name", "") for f in cache.findall("m:cacheFields/m:cacheField", NS)]
                            source = cache.find("m:cacheSource/m:worksheetSource", NS)
                            if source is not None:
                                source_sheet = source.get("sheet")
                                source_range = source.get("ref")
                def field_names(tag):
                    node = table.find(f"m:{tag}", NS)
                    if node is None:
                        return []
                    names = []
                    for field in node.findall("m:field", NS):
                        idx = int(field.get("x", "-1"))
                        names.append(cache_fields[idx] if 0 <= idx < len(cache_fields) else ("__data__" if idx == -2 else f"field[{idx}]"))
                    return names
                data_fields = []
                for field in table.findall("m:dataFields/m:dataField", NS):
                    idx = int(field.get("fld", "-1"))
                    data_fields.append({
                        "name": field.get("name", ""),
                        "field": cache_fields[idx] if 0 <= idx < len(cache_fields) else f"field[{idx}]",
                        "aggregation": field.get("subtotal", "sum"),
                        "number_format_id": field.get("numFmtId"),
                        "auto_sort": field.find("m:autoSortScope", NS) is not None,
                    })
                info = {
                    "sheet": sheet.get("name", ""),
                    "source_sheet": source_sheet,
                    "source_range": source_range,
                    "name": table.get("name", ""),
                    "location": (table.find("m:location", NS).get("ref", "") if table.find("m:location", NS) is not None else ""),
                    "row_fields": field_names("rowFields"),
                    "column_fields": field_names("colFields"),
                    "page_fields": [
                        cache_fields[int(f.get("fld", "-1"))] if 0 <= int(f.get("fld", "-1")) < len(cache_fields) else f"field[{f.get('fld', '-1')}]"
                        for f in table.findall("m:pageFields/m:pageField", NS)
                    ],
                    "page_filters": {
                        cache_fields[int(f.get("fld", "-1"))]: [
                            _shared_item_label(cache, int(f.get("fld", "-1")), int(v))
                            for v in (f.get("item") or "").split()
                        ]
                        for f in table.findall("m:pageFields/m:pageField", NS)
                        if f.get("item")
                    } or _hidden_page_filters(table, cache, cache_fields),
                    "sort": {
                        "by": next((d["name"] for d in data_fields if d.get("auto_sort")), None),
                    },
                    "data_fields": data_fields,
                    "row_grand": table.get("rowGrandTotals", "1") == "1",
                    "column_grand": table.get("colGrandTotals", "1") == "1",
                    "style": (table.find("m:pivotTableStyleInfo", NS).get("name", "") if table.find("m:pivotTableStyleInfo", NS) is not None else ""),
                    "row_layout": "compact" if table.get("compact") == "1" else "outline" if table.get("outlineData") == "1" else "tabular",
                    "merge_labels": table.get("mergeItem", "0") == "1",
                    "table_part": table_path,
                }
                info["style_display"] = _pivot_style_display(info["style"])
                info["style_details"] = _pivot_style_details(contents, table)
                result.append(info)
    if pivot_name is not None:
        result = [item for item in result if item.get("name") == pivot_name]
    if pivot_sheet is not None:
        result = [item for item in result if item.get("sheet") == pivot_sheet]
    return result


def read_pivot_tables(path: str | Path, *, pivot_name: str | None = None, pivot_sheet: str | None = None) -> list[dict[str, object]]:
    """Alias for :func:`inspect_pivot_tables` for model-facing callers."""
    return inspect_pivot_tables(path, pivot_name=pivot_name, pivot_sheet=pivot_sheet)


def delete_pivot_table(path: str | Path, *, pivot_name: str, pivot_sheet: str | None = None) -> None:
    """Delete one standard pivot table while preserving ordinary workbook parts."""
    src = out = Path(path)
    _ensure_file(src)
    info = _select_pivot(src, pivot_name, pivot_sheet)
    with zipfile.ZipFile(src) as zin:
        contents = {name: zin.read(name) for name in zin.namelist()}
    table_path = info["table_part"]
    sheet_path = _sheet_path(contents, info["sheet"])
    sheet_rel_path = posixpath.dirname(sheet_path) + "/_rels/" + posixpath.basename(sheet_path) + ".rels"
    table_rel_path = posixpath.dirname(table_path) + "/_rels/" + posixpath.basename(table_path) + ".rels"
    cache_path = None
    records_path = None
    cache_rel_path = None
    if table_rel_path in contents:
        table_rels = ET.fromstring(contents[table_rel_path])
        cache_rel = next((r for r in table_rels if r.get("Type", "").endswith("/pivotCacheDefinition")), None)
        if cache_rel is not None:
            cache_path = _resolve_part(table_path, cache_rel.get("Target", ""))
            cache_rel_path = posixpath.dirname(cache_path) + "/_rels/" + posixpath.basename(cache_path) + ".rels"
            if cache_rel_path in contents:
                cache_rels = ET.fromstring(contents[cache_rel_path])
                records_rel = next((r for r in cache_rels if r.get("Type", "").endswith("/pivotCacheRecords")), None)
                if records_rel is not None:
                    records_path = _resolve_part(cache_path, records_rel.get("Target", ""))
    if sheet_rel_path in contents:
        sheet_rels = ET.fromstring(contents[sheet_rel_path])
        for rel in list(sheet_rels):
            if rel.get("Type", "").endswith("/pivotTable") and _resolve_part(sheet_path, rel.get("Target", "")) == table_path:
                sheet_rels.remove(rel)
        contents[sheet_rel_path] = ET.tostring(sheet_rels, encoding="utf-8", xml_declaration=True)
    _clear_sheet_range(contents, sheet_path, _existing_pivot_area(info))
    contents.pop(table_path, None)
    contents.pop(table_rel_path, None)
    removed = {table_path, table_rel_path}
    if cache_path:
        other_cache_users = False
        for name, data in contents.items():
            if not name.startswith("xl/pivotTables/_rels/") or not name.endswith(".xml.rels"):
                continue
            root = ET.fromstring(data)
            table_part = name.replace("/_rels/", "/").removesuffix(".rels")
            if any(r.get("Type", "").endswith("/pivotCacheDefinition") and _resolve_part(table_part, r.get("Target", "")) == cache_path for r in root):
                other_cache_users = True
                break
        if not other_cache_users:
            contents.pop(cache_path, None); removed.add(cache_path)
            if records_path:
                contents.pop(records_path, None); removed.add(records_path)
            if cache_rel_path:
                contents.pop(cache_rel_path, None); removed.add(cache_rel_path)
            _remove_workbook_cache_reference(contents, cache_path)
    _remove_content_type_overrides(contents, removed)
    _atomic_zip_write(out, contents)


def update_pivot_table(path: str | Path, *, pivot_name: str, pivot_sheet: str | None = None,
                       row_grand: bool | None = None, column_grand: bool | None = None,
                       table_style: str | None = None, row_layout: str | None = None,
                       subtotal_location: str | None = None, merge_labels: bool | None = None,
                       grand_total_name: str | None = None, value_captions: list[str] | None = None,
                       number_format: str | None = None, value_number_formats: list[str] | None = None,
                       row_fields: list[str] | None = None, column_fields: list[str] | None = None,
                       value_fields: list[str] | None = None, page_fields: list[str] | None = None,
                       aggregations: list[str] | None = None,
                       page_filters: dict[str, str | list[str]] | None = None,
                       sort_by: str | None = None, sort_order: str | None = None) -> None:
    """Update settings or field layout without changing the pivot cache/source.

    For axis fields, ``None`` preserves the current layout and ``[]`` clears
    that axis. The value axis must remain non-empty.

    ``page_filters`` / ``sort_by`` / ``sort_order`` are the same as in
    :func:`create_pivot_table`; ``None`` preserves the current value.
    """
    src = out = Path(path)
    _ensure_file(src)
    info = _select_pivot(src, pivot_name, pivot_sheet)
    if table_style is not None and not re.fullmatch(r"PivotStyle(?:Light|Medium|Dark)\d{1,2}", table_style):
        raise PivotError("table_style must look like PivotStyleLight16")
    if row_layout is not None and row_layout not in {"compact", "tabular", "outline"}:
        raise PivotError("row_layout must be compact, tabular or outline")
    if subtotal_location is not None and subtotal_location not in {"top", "bottom"}:
        raise PivotError("subtotal_location must be top or bottom")
    with zipfile.ZipFile(src) as zin:
        contents = {name: zin.read(name) for name in zin.namelist()}
    table_path = info["table_part"]
    root = ET.fromstring(contents[table_path])
    layout_requested = any(arg is not None for arg in (row_fields, column_fields, value_fields, page_fields, aggregations, page_filters, sort_by, sort_order))
    current_row_fields = list(info["row_fields"])
    current_column_fields = [f for f in info["column_fields"] if f != "__data__"]
    requested_row_grand = info["row_grand"] if row_grand is None else bool(row_grand)
    requested_column_grand = info["column_grand"] if column_grand is None else bool(column_grand)
    if layout_requested:
        source_sheet, source_range = _pivot_source(contents, table_path)
        # 源数据按 OOXML 缓存值解析（公式列取 <v> 计算值，不依赖 openpyxl data_only）
        headers, rows = _read_source_rows(src, source_sheet, source_range)
        existing_values = [item["field"] for item in info["data_fields"]]
        # ``None`` means preserve the current axis; an empty list explicitly
        # clears it so that row-only/column-only layouts can be requested.
        row_fields = list(info["row_fields"]) if row_fields is None else list(row_fields)
        column_fields = list(current_column_fields) if column_fields is None else list(column_fields)
        page_fields = list(page_fields if page_fields is not None else info["page_fields"])
        # page_filters: None preserves current; validate its keys are page fields
        if page_filters is None:
            page_filters = dict(info["page_filters"])
        elif not isinstance(page_filters, dict):
            raise PivotError("page_filters must be a dict of {field: value_or_list}")
        for field in page_filters:
            if field not in page_fields:
                raise PivotError(f"page_filters field is not a page field: {field}")
        value_fields = list(existing_values) if value_fields is None else list(value_fields)
        if not value_fields:
            raise PivotError("value_fields must be a non-empty list of field names")
        for fields, label in ((row_fields, "row_fields"), (column_fields, "column_fields"), (value_fields, "value_fields"), (page_fields, "page_fields")):
            # value_fields 允许同一源列多次出现（不同聚合），内部不去重；其余区域需去重。
            if label != "value_fields" and len(set(fields)) != len(fields): raise PivotError(f"{label} cannot contain duplicates")
            if any(field not in headers for field in fields): raise PivotError(f"field not found in pivot cache source: {fields}")
        # 跨区域互斥：row/column/page 相互不重叠，value 集合与 row/column/page 不重叠；
        # value 内部重复（同列多聚合）合法。
        if set(row_fields) & (set(column_fields) | set(page_fields)) or set(column_fields) & set(page_fields):
            raise PivotError("the same source field cannot be used in multiple pivot areas")
        if set(value_fields) & (set(row_fields) | set(column_fields) | set(page_fields)):
            raise PivotError("the same source field cannot be used in multiple pivot areas")
        if aggregations is None:
            reverse_agg = {"sum": "sum", "count": "count", "countNums": "count_nums", "average": "average", "max": "max", "min": "min", "product": "product", "stdDev": "stdev", "var": "var"}
            aggregations = [reverse_agg.get(item["aggregation"], "sum") for item in info["data_fields"]]
            if len(aggregations) == 1 and len(value_fields) > 1: aggregations *= len(value_fields)
            elif len(aggregations) != len(value_fields): aggregations = ["sum"] * len(value_fields)
        elif len(aggregations) == 1 and len(value_fields) > 1:
            aggregations = list(aggregations) * len(value_fields)
        if len(aggregations) != len(value_fields) or any(a not in _AGG_CAPTION for a in aggregations):
            raise PivotError("aggregations must match value_fields")
        result = _aggregate(rows, headers, {str(h): i for i, h in enumerate(headers)}, row_fields, column_fields, value_fields, aggregations, page_filters=page_filters)
        current_row_fields = list(row_fields)
        current_column_fields = list(column_fields)
        effective_row_grand = bool(requested_row_grand and current_row_fields)
        effective_column_grand = bool(requested_column_grand and current_column_fields)
        current_layout = info["row_layout"]
        captions = value_captions or [
            info["data_fields"][i]["name"] if i < len(info["data_fields"]) else f"{_AGG_CAPTION[aggregations[i]]}:{value_fields[i]}"
            for i in range(len(value_fields))
        ]
        if value_number_formats is not None and len(value_number_formats) != len(value_fields):
            raise PivotError("value_number_formats must match value_fields length")
        # sort: None preserves current; resolve order and reorder rows before build
        sort_explicit = sort_by is not None or sort_order is not None
        if sort_explicit:
            if sort_by is None:
                sort_by = info['sort']['by']
            if sort_order is None:
                sort_order = 'descending'
        else:
            # Only a layout update was requested: keep the current sort field but
            # do NOT force a direction. Reuse the live display order so an
            # ascending sort set earlier survives a plain layout change instead
            # of being reset to descending.
            sort_by = info['sort']['by']
        if sort_by is not None:
            if len(row_fields) != 1:
                raise PivotError('sort_by currently supports a single row field')
            if sort_explicit:
                _sort_result_rows(result, value_fields, aggregations, captions, sort_by, sort_order)
            else:
                cache_path = _cache_parts(contents, table_path)[0]
                order = _read_display_order(contents, table_path, cache_path, row_fields)
                if order:
                    seen = set(result['rows'])
                    ordered = [k for k in order if k in seen]
                    ordered += [k for k in result['rows'] if k not in set(order)]
                    result['rows'] = ordered
        # 数据区位置规则（对齐 Excel/WPS 原生）：加页字段时数据区下移 1 行腾位，
        # 删页字段时数据区保持不动、仅页字段区重排。
        _loc_old = _top_left(info.get("location", "A3"))
        _lm = re.fullmatch(r"([A-Z]+)(\d+)", _loc_old)
        _lc, _lr = _lm.group(1), int(_lm.group(2))
        _old_pf = len(info.get("page_fields", []))
        _new_pf = len(page_fields)
        if _new_pf > _old_pf:
            _lr = _lr + (_new_pf - _old_pf)
        _lr = max(_lr, _new_pf + 2)
        _loc = f"{_lc}{_lr}"
        new_root = _build_pivot_definition(info["sheet"], headers, rows, result, row_fields, column_fields, value_fields, aggregations, effective_row_grand, effective_column_grand, number_format, value_number_formats, info["style"], page_fields, root.get("grandTotalCaption", "总计"), captions, row_layout or current_layout, subtotal_location or "bottom", merge_labels if merge_labels is not None else info["merge_labels"], root.get("name", info["name"]), _loc, page_filters, sort_by, sort_order)
        new_area = _occupied_pivot_ref(new_root.find("m:location", NS).get("ref"), page_fields)
        _validate_pivot_expansion(src, contents, info, new_area)
        new_root.set("name", root.get("name", info["name"]))
        new_root.set("cacheId", root.get("cacheId", "0"))
        if number_format is None:
            for old, new in zip(root.findall("m:dataFields/m:dataField", NS), new_root.findall("m:dataFields/m:dataField", NS)):
                if old.get("numFmtId") is not None: new.set("numFmtId", old.get("numFmtId"))
        root = new_root
    if row_grand is not None:
        root.set("rowGrandTotals", "1" if requested_row_grand and current_row_fields else "0")
    elif layout_requested:
        root.set("rowGrandTotals", "1" if requested_row_grand and current_row_fields else "0")
    if column_grand is not None:
        root.set("colGrandTotals", "1" if requested_column_grand and current_column_fields else "0")
    elif layout_requested:
        root.set("colGrandTotals", "1" if requested_column_grand and current_column_fields else "0")
    if grand_total_name is not None: root.set("grandTotalCaption", grand_total_name)
    if merge_labels is not None: root.set("mergeItem", "1" if merge_labels else "0")
    if row_layout is not None:
        root.set("compact", "1" if row_layout == "compact" else "0")
        root.set("outline", "1" if row_layout != "compact" else "0")
        root.set("outlineData", "1" if row_layout == "outline" else "0")
    if subtotal_location is not None:
        row_idxs = {int(f.get("x", "-1")) for f in root.findall("m:rowFields/m:field", NS)}
        for idx, field in enumerate(root.findall("m:pivotFields/m:pivotField", NS)):
            if idx in row_idxs: field.set("subtotalTop", "1" if subtotal_location == "top" else "0")
    if table_style is not None:
        style = root.find("m:pivotTableStyleInfo", NS)
        if style is None: style = ET.SubElement(root, f"{{{MAIN_NS}}}pivotTableStyleInfo")
        style.set("name", table_style)
    dfs = root.findall("m:dataFields/m:dataField", NS)
    if value_captions is not None:
        if len(value_captions) != len(dfs): raise PivotError("value_captions length must match data fields")
        for field, caption in zip(dfs, value_captions): field.set("name", caption)
    if number_format is not None:
        fmt_id = str(_NUMFMT_IDS.get(number_format, 0))
        for field in dfs: field.set("numFmtId", fmt_id)
    if value_number_formats is not None:
        if len(value_number_formats) != len(dfs): raise PivotError("value_number_formats length must match data fields")
        for field, fmt in zip(dfs, value_number_formats): field.set("numFmtId", str(_NUMFMT_IDS.get(fmt, 0)))
    contents[table_path] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    if layout_requested:
        # rewrite the visible preview cells to match the new layout; clear the
        # old region (its extent may differ from the new location)
        _refresh_preview(out, pivot_name, pivot_sheet,
                         clear_ref=_existing_pivot_area(info),
                         contents=contents)
    else:
        _atomic_zip_write(out, contents)



def sync_pivot_table(path: str | Path, *, pivot_name: str, pivot_sheet: str | None = None) -> dict[str, object]:
    """Refresh the pivot from its fixed worksheet source range."""
    path = Path(path)
    _ensure_file(path)
    info = _select_pivot(path, pivot_name, pivot_sheet)
    with zipfile.ZipFile(path) as zin:
        contents = {name: zin.read(name) for name in zin.namelist()}
    old_sheet, old_range = _pivot_source(contents, info["table_part"])
    contents = _refresh_or_update_source(path, pivot_name, pivot_sheet, None, None)
    # rewrite the visible preview cells from the refreshed cache (same layout)
    _refresh_preview(path, pivot_name, pivot_sheet, contents=contents)
    return {"action": "refresh", "source_sheet": old_sheet, "source_range": old_range}


def clear_pivot_table(path: str | Path, *, pivot_name: str, pivot_sheet: str | None = None) -> None:
    """Clear a pivot layout while keeping its table part and cache."""
    path = Path(path)
    _ensure_file(path)
    info = _select_pivot(path, pivot_name, pivot_sheet)
    with zipfile.ZipFile(path) as zin:
        contents = {name: zin.read(name) for name in zin.namelist()}
    table_path = info["table_part"]
    root = ET.fromstring(contents[table_path])
    for tag in ("rowFields", "rowItems", "colFields", "colItems", "pageFields", "dataFields"):
        for node in root.findall(f"m:{tag}", NS): root.remove(node)
    for field in root.findall("m:pivotFields/m:pivotField", NS):
        for attr in ("axis", "dataField"):
            field.attrib.pop(attr, None)
    root.set("rowGrandTotals", "0"); root.set("colGrandTotals", "0")
    contents[table_path] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    _clear_sheet_range(contents, _sheet_path(contents, info["sheet"]),
                       _existing_pivot_area(info))
    _atomic_zip_write(path, contents)


def _refresh_or_update_source(path: Path, pivot_name: str, pivot_sheet: str | None, source_sheet: str | None, source_range: str | None) -> dict:
    _ensure_file(path)
    info = _select_pivot(path, pivot_name, pivot_sheet)
    with zipfile.ZipFile(path) as zin:
        contents = {name: zin.read(name) for name in zin.namelist()}
    table_path = info["table_part"]
    cache_path, cache_rel_path, records_path = _cache_parts(contents, table_path)
    if _cache_is_shared(contents, cache_path, table_path):
        raise PivotError("pivot cache is shared by multiple pivot tables; refresh/update was refused")
    if source_sheet is None:
        source_sheet, source_range = _pivot_source(contents, table_path)
    if not source_sheet or not source_range:
        raise PivotError("pivot source must be a worksheet range")
    headers, rows = _read_source_rows(path, source_sheet, source_range)
    cache = ET.fromstring(contents[cache_path])
    old_headers = [f.get("name", "") for f in cache.findall("m:cacheFields/m:cacheField", NS)]
    if headers != old_headers:
        raise PivotError("source header schema changed; field add/remove/rename is not supported")
    contents[cache_path] = ET.tostring(_build_cache_definition(source_sheet, source_range, headers, rows), encoding="utf-8", xml_declaration=True)
    contents[records_path] = ET.tostring(_build_cache_records(headers, rows), encoding="utf-8", xml_declaration=True)
    return contents


def _ensure_file(src: Path) -> None:
    if not src.is_file(): raise FileNotFoundError(src)


def _select_pivot(path: Path, name: str, sheet: str | None, *, contents=None):
    tables = inspect_pivot_tables(path) if contents is None else _inspect_pivot_contents(contents)
    matches = [p for p in tables if p["name"] == name and (sheet is None or p["sheet"] == sheet)]
    if not matches: raise PivotError(f"pivot table not found: {sheet + '!' if sheet else ''}{name}")
    if len(matches) > 1: raise PivotError(f"pivot table name is ambiguous: {name}; specify pivot_sheet")
    return matches[0]


def _remove_workbook_cache_reference(contents, cache_path):
    wb = ET.fromstring(contents["xl/workbook.xml"]); rels = ET.fromstring(contents["xl/_rels/workbook.xml.rels"])
    for rel in list(rels):
        if rel.get("Type", "").endswith("/pivotCacheDefinition") and _resolve_part("xl/workbook.xml", rel.get("Target", "")) == cache_path:
            rid = rel.get("Id"); rels.remove(rel)
            caches = wb.find("m:pivotCaches", NS)
            if caches is not None:
                for node in list(caches):
                    if node.get(f"{{{REL_NS}}}id") == rid: caches.remove(node)
    contents["xl/workbook.xml"] = ET.tostring(wb, encoding="utf-8", xml_declaration=True)
    contents["xl/_rels/workbook.xml.rels"] = ET.tostring(rels, encoding="utf-8", xml_declaration=True)


def _remove_content_type_overrides(contents, parts):
    root = ET.fromstring(contents["[Content_Types].xml"])
    for node in list(root.findall("ct:Override", NS)):
        if node.get("PartName", "").lstrip("/") in parts: root.remove(node)
    contents["[Content_Types].xml"] = ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _clear_sheet_range(contents, sheet_path, ref):
    if not ref or sheet_path not in contents:
        return
    try:
        min_col, min_row, max_col, max_row = _parse_a1_range(ref)
    except PivotError:
        return
    root = ET.fromstring(contents[sheet_path])
    for row in root.findall("m:sheetData/m:row", NS):
        for cell in list(row):
            if cell.tag != f"{{{MAIN_NS}}}c":
                continue
            coord = cell.get("r", "")
            match = re.fullmatch(r"([A-Z]+)(\d+)", coord.upper())
            if not match:
                continue
            from openpyxl.utils import column_index_from_string
            col, rnum = column_index_from_string(match.group(1)), int(match.group(2))
            if min_col <= col <= max_col and min_row <= rnum <= max_row:
                row.remove(cell)
    contents[sheet_path] = ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _date_serial(v):
    """把 date/datetime 对象或日期文本换算成 Excel 序列数（基准 1899-12-30）。

    与 _serial_to_date 互为逆运算：日期列在 sheet XML 的 <v> 里存的是浮点序列数
    （如 2025-06-12 -> 45820.0）。页字段筛选时若筛选值用 date/datetime 对象或日期
    文本，需先换算成序列数才能与缓存值匹配。非日期形式返回 None。
    """
    if isinstance(v, datetime):
        return (v - datetime(1899, 12, 30)).days
    if isinstance(v, date):
        return (v - date(1899, 12, 30)).days
    if isinstance(v, str):
        s = v.strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d"):
            try:
                return (datetime.strptime(s, fmt) - datetime(1899, 12, 30)).days
            except ValueError:
                continue
    return None


def _matches_filter(val, wanted):
    """判断缓存值 ``val`` 是否命中筛选选中集 ``wanted``。

    日期字段的缓存值是 Excel 序列数（如 45820.0），而筛选值可能是 date/datetime
    对象或日期文本（如 '2025-06-12'），两者直接比较永不相等、会把所有项都判为
    “未选中”。统一换算成序列数比较，也兼容普通文本/数值筛选（直接命中）。
    """
    if val in wanted:
        return True
    if isinstance(val, (int, float)):
        for w in wanted:
            ser = _date_serial(w)
            if ser is not None and float(ser) == float(val):
                return True
    return False


def _normalize_page_filters(page_filters):
    """Normalize page filter values to a list of selected items per field."""
    if not page_filters:
        return {}
    normalized = {}
    for field, wanted in page_filters.items():
        values = [wanted] if not isinstance(wanted, (list, tuple)) else list(wanted)
        if not values:
            continue
        normalized[field] = values
    return normalized

def _aggregate(rows, headers, header_map, row_fields, column_fields, value_fields, aggregations, page_filters=None):
    ris = [header_map[field] for field in row_fields]
    cis, vis = [header_map[field] for field in column_fields], [header_map[field] for field in value_fields]
    selections = _normalize_page_filters(page_filters)
    pis = {field: header_map[field] for field in selections}
    # count-style aggregations do not need numeric coercion; a text column
    # (e.g. order ids) can still be counted.
    counting = [agg in {"count", "count_nums"} for agg in aggregations]
    row_values = OrderedDict()
    col_values = OrderedDict()
    buckets = {}
    for row in rows:
        rv, cv = tuple(row[i] for i in ris), tuple(row[i] for i in cis)
        if any(value is None for value in rv) or any(value is None for value in cv):
            continue
        skip = False
        for field, wanted in selections.items():
            cell = row[pis[field]]
            if not _matches_filter(cell, wanted):
                skip = True
                break
        if skip:
            continue
        numbers = []
        for idx, vi in enumerate(vis):
            vv = row[vi]
            if vv is None:
                numbers = []
                break
            if idx < len(counting) and counting[idx]:
                numbers.append(1.0)
                continue
            try:
                numbers.append(float(vv))
            except (TypeError, ValueError):
                raise PivotError(f"value field contains non-numeric data: {vv!r}")
        if not numbers:
            continue
        row_values.setdefault(rv, len(row_values))
        col_values.setdefault(cv, len(col_values))
        bucket = buckets.setdefault((rv, cv), [[] for _ in value_fields])
        for i, number in enumerate(numbers):
            bucket[i].append(number)
    totals = {key: [_reduce(values, agg) for values, agg in zip(value_lists, aggregations)] for key, value_lists in buckets.items()}
    return {
        "rows": list(row_values),
        "cols": list(col_values),
        "totals": totals,
        "buckets": buckets,
        "aggregations": aggregations,
    }

def _sort_result_rows(result, value_fields, aggregations, value_captions, sort_by, sort_order):
    """Sort outer row keys by an aggregated value field (static reorder).

    ``sort_by`` matches a value field caption (value_captions entry, else the
    default caption "求和项:X"). Sorting is stable for equal keys.

    Key-type note: result["rows"] holds bare row keys (e.g. ("丁",)) while
    result["totals"] is keyed by (row_key, col_key) compound tuples, so a
    direct ``totals.get(row_key)`` always misses. Each row key's sort value is
    therefore summed across all its column buckets.
    """
    captions = value_captions or [f"{_AGG_CAPTION[a]}:{f}" for f, a in zip(value_fields, aggregations)]
    if sort_by not in captions:
        raise PivotError(f"sort_by must be one of the value captions: {captions}")
    vi = captions.index(sort_by)
    agg_by_row = {}
    for (rv, _cv), values in result["totals"].items():
        v = values[vi] if vi < len(values) else None
        agg_by_row[rv] = agg_by_row.get(rv, 0) + (v if isinstance(v, (int, float)) else 0)
    def key(rv):
        value = agg_by_row.get(rv, 0)
        return (value is None, value if value is not None else 0)
    result["rows"].sort(key=key, reverse=(sort_order == "descending"))


def _reduce(values, aggregation):
    if not values:
        return 0
    if aggregation == "sum":
        return sum(values)
    if aggregation in {"count", "count_nums"}:
        return len(values)
    if aggregation == "average":
        return sum(values) / len(values)
    if aggregation == "max":
        return max(values)
    if aggregation == "min":
        return min(values)
    if aggregation == "product":
        return prod(values)
    if aggregation == "stdev":
        return stdev(values) if len(values) > 1 else 0
    if aggregation == "var":
        return variance(values) if len(values) > 1 else 0
    raise PivotError(f"unsupported aggregation: {aggregation}")


def _build_col_seq(cols, col_width, value_count):
    """多值+有列字段时的列展开序列（对齐 WPS 原生：按值分块，块内按列字段
    层级展开，非最内层组后跟小计列）。返回 [(key, vi, kind, group_cols)]：
    kind 为 'item'（key=列组合元组）或 'subtotal'（key=组路径元组）；
    group_cols 为小计列聚合所用的列组合列表（item 时为 None）。"""
    seq = []
    def rec(level, members, vi):
        if level == col_width - 1:
            for c in members:
                seq.append((c, vi, 'item', None))
            return
        groups = OrderedDict()
        for c in members:
            groups.setdefault(c[level], []).append(c)
        for gval, gcols in groups.items():
            rec(level + 1, gcols, vi)
            seq.append((tuple(c[level] for c in ()) + (gval,), vi, 'subtotal', gcols))
    for vi in range(value_count):
        rec(0, cols, vi)
    return seq

def _single_page_value(page_filters, field):
    """Return the single selected value of a page field, else None (multi/off)."""
    if not page_filters:
        return None
    v = page_filters.get(field)
    if isinstance(v, (list, tuple, set)):
        if len(v) == 1:
            v = next(iter(v))
        else:
            return None
    if v is None or v == "":
        return None
    return str(v)


def _write_preview(ws, result, row_fields, column_fields, value_fields, aggregations, row_grand, column_grand, number_format, value_captions, value_number_formats, grand_total_name, start_row=3, start_col=1, page_fields=None, page_filters=None):
    cols = result["cols"]
    rows = result["rows"]
    row_width = len(row_fields)
    col_width = len(column_fields)
    value_count = len(value_fields)
    captions = value_captions or [f"{_AGG_CAPTION[a]}:{f}" for f, a in zip(value_fields, aggregations)]
    display_cols = [(col, vi) for col in cols for vi in range(value_count)]
    col_seq = None  # 仅多值+有列字段时启用按值分块序列
    # 以 A3 为原点的相对布局，整体平移到 (start_row, start_col) 直接落位，
    # 不再依赖 A3 临时区 + move_range（避免同表放置时误动源数据）。
    # 注意：不要把 captions[0] 写到左上角 (start_row,start_col)——标准布局中
    # 该格是行字段名位置（无列字段）或留空（有列字段），值字段名应紧随行/列字段。
    data_start = start_col + row_width
    # 带页字段时，页字段行位于数据区上方 2 行，与 WPS/Excel 按 location 渲染的
    # 页字段筛选区位置一致；否则标题会落到数据区行，出现"筛选器旁无标题"。
    if page_fields:
        # 每个页字段单独占一行（纵向排布），字段名在 A 列、筛选值紧随其后；
        # 最后一个筛选器与值标题之间留 1 行空行分隔（与 Excel/WPS 原生布局一致）。
        for _pi, _fname in enumerate(page_fields):
            page_row = max(1, start_row - len(page_fields) + _pi - 1)
            ws.cell(page_row, start_col, _fname)
            _pv = _single_page_value(page_filters, _fname)
            if _pv is not None:
                ws.cell(page_row, start_col + 1, _pv)
    value_cells = []
    if col_width == 0:
        # 对齐 ET：无列字段时表头结构分两种。
        if value_count > 1:
            # 多值字段：ET 是两行表头（对齐参照 pivotTable1）。
            # 第1行 A 列留空、B 列放"值"标签（值字段虚拟轴）；
            # 第2行 A=行字段名、B 起=各值字段名；数据从第3行开始。
            # 与 location firstHeaderRow=1 / firstDataRow=2 自洽，
            # 保证每个值字段列的表头都落在表头区、样式完整。
            ws.cell(start_row, data_start, "值")
            header_row = start_row + 1
            for j, field in enumerate(row_fields, start_col):
                ws.cell(header_row, j, field)
            for j, (col, vi) in enumerate(display_cols, data_start):
                ws.cell(header_row, j, captions[vi])
        else:
            # 单值字段：对齐 ET（场景1）——上方第 1 行 A 列放值字段名
            # （求和项:X），第 2 行 A=行字段名、B=汇总，数据从第 3 行开始。
            # 与 location firstHeaderRow=2 / firstDataRow=2 自洽。
            # captions 未显式传值时默认已带"汇总方式:"前缀，需避免双重前缀。
            _c0 = captions[0]; _pfx = _AGG_CAPTION[aggregations[0]]
            _top = _c0 if _c0.startswith(_pfx + ":") else f"{_pfx}:{_c0}"
            ws.cell(start_row, start_col, _top)
            header_row = start_row + 1
            for j, field in enumerate(row_fields, start_col):
                ws.cell(header_row, j, field)
            for j, (col, vi) in enumerate(display_cols, data_start):
                ws.cell(header_row, j, "汇总")
    elif col_width >= 1 and value_count > 1:
        # 多值+有列字段：对齐 WPS 原生布局（参考: 销售数据透视表.xlsx）。
        # 第1行 [空, 值, 各列字段名]；第2行 值字段名（每块首列）+ 总计列（caption+汇总）；
        # 第3行起 列字段取值（外层组首列，小计列写"X 汇总"）；行字段名在最后取值行。
        col_seq = _build_col_seq(cols, col_width, value_count)
        ws.cell(start_row, data_start, "值")
        for _lv, _f in enumerate(column_fields):
            ws.cell(start_row, data_start + 1 + _lv, _f)
        _hr = start_row + 1
        _seen = set()
        for j, (ck, vi, kind, _g) in enumerate(col_seq, data_start):
            if vi not in _seen:
                ws.cell(_hr, j, captions[vi])
                _seen.add(vi)
        if column_grand:
            for vi in range(value_count):
                ws.cell(_hr, data_start + len(col_seq) + vi, f"{captions[vi]}汇总")
        _hr += 1
        for _lv in range(col_width):
            _prev_prefix = None
            for j, (ck, vi, kind, _g) in enumerate(col_seq, data_start):
                if kind == 'subtotal':
                    if _lv == len(ck) - 1:
                        ws.cell(_hr, j, f"{ck[_lv]} 汇总")
                    continue
                if _lv == col_width - 1:
                    ws.cell(_hr, j, ck[_lv])
                else:
                    _prefix = ck[:_lv + 1]
                    if _prefix != _prev_prefix:
                        ws.cell(_hr, j, ck[_lv])
                        _prev_prefix = _prefix
            _hr += 1
        # 行字段名放最后一行（与最后一个列字段取值同行）。
        for j, field in enumerate(row_fields, start_col):
            ws.cell(_hr - 1, j, field)
        header_row = _hr - 1
    else:
        # 单值+有列字段：保持 ET 布局（第1行 [值标题, 各列字段名]）。
        col_seq = None
        ws.cell(start_row, start_col, captions[0])
        for _lv, _f in enumerate(column_fields):
            ws.cell(start_row, data_start + _lv, _f)
        _hr = start_row + 1
        for _lv in range(col_width):
            for j, (col, vi) in enumerate(display_cols, data_start):
                ws.cell(_hr, j, col[_lv])
            _hr += 1
        for j, field in enumerate(row_fields, start_col):
            ws.cell(_hr - 1, j, field)
        header_row = _hr - 1
    data_row = header_row + 1
    _use_seq = col_seq is not None
    _data_cols = len(col_seq) if _use_seq else len(display_cols)
    if column_grand and not _use_seq:
        for vi in range(value_count):
            if value_count > 1:
                _gt = f"{captions[vi]}汇总"
            else:
                _gt = grand_total_name
            ws.cell(header_row, data_start + _data_cols + vi, _gt)
    for i, row_key in enumerate(rows, data_row):
        for j, row_value in enumerate(row_key, start_col):
            ws.cell(i, j, row_value)
        if _use_seq:
            for j, (ck, vi, kind, gcols) in enumerate(col_seq, data_start):
                if kind == 'item':
                    value = result["totals"].get((row_key, ck), [0] * value_count)[vi]
                else:
                    value = _reduce([v for c in gcols for v in result["buckets"].get((row_key, c), [[]] * value_count)[vi]], aggregations[vi])
                ws.cell(i, j, value)
                value_cells.append((ws.cell(i, j), vi))
        else:
            for j, (col, vi) in enumerate(display_cols, data_start):
                value = result["totals"].get((row_key, col), [0] * value_count)[vi]
                ws.cell(i, j, value)
                value_cells.append((ws.cell(i, j), vi))
        if column_grand:
            grand_values = [_reduce([v for col in cols for v in result["buckets"].get((row_key, col), [[]] * value_count)[vi]], aggregations[vi]) for vi in range(value_count)]
            for vi, value in enumerate(grand_values):
                ws.cell(i, data_start + _data_cols + vi, value)
                value_cells.append((ws.cell(i, data_start + _data_cols + vi), vi))
    if row_grand:
        total_row = data_row + len(rows)
        ws.cell(total_row, start_col, grand_total_name)
        if _use_seq:
            for j, (ck, vi, kind, gcols) in enumerate(col_seq, data_start):
                if kind == 'item':
                    value = _reduce([v for r in rows for v in result["buckets"].get((r, ck), [[]] * value_count)[vi]], aggregations[vi])
                else:
                    value = _reduce([v for r in rows for c in gcols for v in result["buckets"].get((r, c), [[]] * value_count)[vi]], aggregations[vi])
                ws.cell(total_row, j, value)
                value_cells.append((ws.cell(total_row, j), vi))
        else:
            for j, (col, vi) in enumerate(display_cols, data_start):
                value = _reduce([v for r in rows for v in result["buckets"].get((r, col), [[]] * value_count)[vi]], aggregations[vi])
                ws.cell(total_row, j, value)
                value_cells.append((ws.cell(total_row, j), vi))
        if column_grand:
            grand_values = [_reduce([v for values in result["buckets"].values() for v in values[vi]], aggregations[vi]) for vi in range(value_count)]
            for vi, value in enumerate(grand_values):
                ws.cell(total_row, data_start + _data_cols + vi, value)
                value_cells.append((ws.cell(total_row, data_start + _data_cols + vi), vi))
    if number_format or value_number_formats:
        for cell, vi in value_cells:
            cell.number_format = number_format or (value_number_formats[vi] if value_number_formats else "General")






def _parse_cell_ref(ref: str):
    from openpyxl.utils import column_index_from_string
    c1, r1, c2, r2 = _parse_a1_range(f"{ref}:{ref}")
    return c1, r1

def _display_grid(result, row_fields, column_fields, value_fields, aggregations, row_grand, column_grand, value_captions, grand_total_name, page_fields=None, page_filters=None):
    """Pure computation of the displayed pivot cells (no openpyxl).

    Returns ``(grid, out_rows, out_cols, value_cell_keys)`` where ``grid`` maps
    ``(row_offset, col_offset)`` (rows are 0-based, columns are 1-based) to
    ``(value, is_number)`` and ``value_cell_keys`` lists ``(row, col, vi)``.
    """
    cols = result["cols"]
    rows = result["rows"]
    row_width = len(row_fields)
    data_start = row_width + 1
    col_width = len(column_fields)
    value_count = len(value_fields)
    captions = value_captions or [f"{_AGG_CAPTION[a]}:{f}" for f, a in zip(value_fields, aggregations)]
    display_cols = [(col, vi) for col in cols for vi in range(value_count)]
    grid = {}
    if col_width == 0 and value_count > 1:
        # 多值 + 无列字段：顶部行为"值"标签（值字段虚拟轴），置于 data_start 列
        # （= B 列，row_width=1 时），左上角留空；与 create 的 _write_preview 布局一致。
        grid[(0, data_start)] = ("值", False)
    elif value_count == 1:
        # 单值字段：左上角按"汇总方式:字段名"显示（如 求和项:参考人数）
        # captions 未显式传值时默认已带"汇总方式:"前缀，需避免双重前缀。
        _c0 = captions[0]; _pfx = _AGG_CAPTION[aggregations[0]]
        _top = _c0 if _c0.startswith(_pfx + ":") else f"{_pfx}:{_c0}"
        grid[(0, 1)] = (_top, False)
    else:
        # 多值 + 有列字段：左上角放第一个值字段名（保留原行为）
        grid[(0, 1)] = (captions[0], False)
    # 带页字段时，页字段行位于数据区上方 2 行（负偏移，相对 top-left），
    # 与 WPS/Excel 渲染的页字段筛选区一致；筛选值列紧随标题列。
    if page_fields:
        # 每个页字段单独占一行（纵向排布）：字段名在 A 列、筛选值紧随其后；
        # 最后一个筛选器与值标题之间留 1 行空行分隔（与 Excel/WPS 原生布局一致）。
        for _pi, _fname in enumerate(page_fields):
            pf_row = -(len(page_fields) - _pi) - 1
            grid[(pf_row, 1)] = (_fname, False)
            _pv = _single_page_value(page_filters, _fname)
            if _pv is not None:
                grid[(pf_row, 2)] = (_pv, False)
    value_cell_keys = []
    if col_width == 0:
        header_row = 1
        for j, field in enumerate(row_fields, 1):
            grid[(header_row, j)] = (field, False)
        for j, (col, vi) in enumerate(display_cols, data_start):
            grid[(header_row, j)] = ("汇总" if value_count == 1 else captions[vi], False)
    elif col_width == 1:
        grid[(0, data_start)] = (column_fields[0], False)
        header_row = 1
        for j, field in enumerate(row_fields, 1):
            grid[(header_row, j)] = (field, False)
        for j, (col, vi) in enumerate(display_cols, data_start):
            grid[(header_row, j)] = (col[0] if value_count == 1 else f"{col[0]} ({captions[vi]})", False)
    else:
        for level, field in enumerate(column_fields):
            header_row = level
            for j, (col, vi) in enumerate(display_cols, data_start):
                label = col[level]
                if level == col_width - 1 and value_count > 1:
                    label = f"{label} ({captions[vi]})"
                grid[(header_row, j)] = (label, False)
        header_row = col_width
        for j, field in enumerate(row_fields, 1):
            grid[(header_row, j)] = (field, False)
    data_row = header_row + 1
    if column_grand:
        for vi in range(value_count):
            grid[(header_row, data_start + len(display_cols) + vi)] = (
                grand_total_name if value_count == 1 else f"{grand_total_name} ({captions[vi]})", False)
    for i, row_key in enumerate(rows, data_row):
        for j, row_value in enumerate(row_key, 1):
            grid[(i, j)] = (row_value, False)
        for j, (col, vi) in enumerate(display_cols, data_start):
            value = result["totals"].get((row_key, col), [0] * value_count)[vi]
            grid[(i, j)] = (value, True)
            value_cell_keys.append((i, j, vi))
        if column_grand:
            grand_values = [_reduce([v for col in cols for v in result["buckets"].get((row_key, col), [[]] * value_count)[vi]], aggregations[vi]) for vi in range(value_count)]
            for vi, value in enumerate(grand_values):
                grid[(i, data_start + len(display_cols) + vi)] = (value, True)
                value_cell_keys.append((i, data_start + len(display_cols) + vi, vi))
    if row_grand:
        total_row = data_row + len(rows)
        grid[(total_row, 1)] = (grand_total_name, False)
        for j, (col, vi) in enumerate(display_cols, data_start):
            value = _reduce([v for r in rows for v in result["buckets"].get((r, col), [[]] * value_count)[vi]], aggregations[vi])
            grid[(total_row, j)] = (value, True)
            value_cell_keys.append((total_row, j, vi))
        if column_grand:
            grand_values = [_reduce([v for values in result["buckets"].values() for v in values[vi]], aggregations[vi]) for vi in range(value_count)]
            for vi, value in enumerate(grand_values):
                grid[(total_row, data_start + len(display_cols) + vi)] = (value, True)
                value_cell_keys.append((total_row, data_start + len(display_cols) + vi, vi))
    out_rows = max(r for (r, _c) in grid) + 1
    out_cols = max(c for (_r, c) in grid)
    return grid, out_rows, out_cols, value_cell_keys

def _num_text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, float)):
        return repr(value)
    return str(value)

def _rewrite_sheet_display(contents, sheet_path, clear_ref, top_left, grid, value_cell_keys, value_numfmt, fmt_s_map):
    """Rewrite static preview cells of a worksheet via raw XML (no openpyxl)."""
    from openpyxl.utils import column_index_from_string
    root = ET.fromstring(contents[sheet_path])
    sheet_data = root.find(f"{{{MAIN_NS}}}sheetData")
    if sheet_data is None:
        raise PivotError("sheet has no sheetData")
    c1, r1, c2, r2 = _parse_a1_range(clear_ref)
    for row in list(sheet_data.findall(f"{{{MAIN_NS}}}row")):
        try:
            rr = int(row.get("r"))
        except (TypeError, ValueError):
            continue
        if r1 <= rr <= r2:
            for cell in list(row.findall(f"{{{MAIN_NS}}}c")):
                cre = cell.get("r", "")
                if cre:
                    cc = column_index_from_string("".join(ch for ch in cre if ch.isalpha()))
                    if c1 <= cc <= c2:
                        row.remove(cell)
            if not row.findall(f"{{{MAIN_NS}}}c"):
                sheet_data.remove(row)
    top_col, top_row = _parse_cell_ref(top_left)
    row_cache = {int(r.get("r")): r for r in sheet_data.findall(f"{{{MAIN_NS}}}row")}
    for (r0, c0), (value, is_number) in grid.items():
        ar = top_row + r0
        if ar < 1:
            ar = 1
        ac = top_col + (c0 - 1)
        cell_ref = f"{_col_letter(ac)}{ar}"
        row = row_cache.get(ar)
        if row is None:
            row = ET.Element(f"{{{MAIN_NS}}}row", {"r": str(ar)})
            row_cache[ar] = row
            sheet_data.append(row)
        cell = next((cl for cl in row.findall(f"{{{MAIN_NS}}}c") if cl.get("r") == cell_ref), None)
        if cell is None:
            cell = ET.Element(f"{{{MAIN_NS}}}c", {"r": cell_ref})
            row.append(cell)
        for attr in ("t", "s"):
            cell.attrib.pop(attr, None)
        for child in list(cell):
            cell.remove(child)
        if is_number:
            cell.set("t", "n")
            v = ET.SubElement(cell, f"{{{MAIN_NS}}}v")
            v.text = _num_text(value)
            for (kr, kc, vi) in value_cell_keys:
                if kr == r0 and kc == c0:
                    nid = value_numfmt[vi] if 0 <= vi < len(value_numfmt) else None
                    s = fmt_s_map.get(int(nid)) if nid is not None else None
                    if s is not None:
                        cell.set("s", str(s))
                    break
        else:
            cell.set("t", "inlineStr")
            ise = ET.SubElement(cell, f"{{{MAIN_NS}}}is")
            te = ET.SubElement(ise, f"{{{MAIN_NS}}}t")
            te.text = str(value)
    for row in list(sheet_data):
        row[:] = sorted(row.findall(f"{{{MAIN_NS}}}c"), key=lambda cl: column_index_from_string("".join(ch for ch in cl.get("r", "") if ch.isalpha())))
    sheet_data[:] = sorted(sheet_data.findall(f"{{{MAIN_NS}}}row"), key=lambda r: int(r.get("r")))
    ET.register_namespace("", MAIN_NS)
    contents[sheet_path] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return contents

def _read_display_order(contents, table_path, cache_path, row_fields):
    """Read current row display order from the pivot table XML so a refresh
    preserves the sort direction (manual order) instead of recomputing it."""
    table = ET.fromstring(contents[table_path])
    cache = ET.fromstring(contents[cache_path])
    cache_fields = cache.findall("m:cacheFields/m:cacheField", NS)
    name_idx = {f.get("name"): i for i, f in enumerate(cache_fields)}
    val_maps = []
    for rf in row_fields:
        fi = name_idx.get(rf)
        vm = {}
        if fi is not None:
            shared = cache_fields[fi].find("m:sharedItems", NS)
            if shared is not None:
                for i, entry in enumerate(shared):
                    vm[i] = entry.get("v", "")
        val_maps.append(vm)
    rowitems = table.find("m:rowItems", NS)
    if rowitems is None:
        return []
    order = []
    for item in rowitems.findall("m:i", NS):
        if item.get("t") == "grand":
            continue
        xs = [x.get("v") for x in item.findall("m:x", NS)]
        key = tuple((val_maps[j].get(int(xs[j]), "") if (j < len(xs) and xs[j] is not None) else "") for j in range(len(row_fields)))
        order.append(key)
    return order

def _styles_fmt_map(contents):
    """Build {numFmtId: style-index} from styles.xml cellXfs."""
    root = ET.fromstring(contents["xl/styles.xml"])
    cellxfs = root.find("m:cellXfs", NS)
    m = {}
    if cellxfs is not None:
        for i, xf in enumerate(cellxfs.findall("m:xf", NS)):
            nid = xf.get("numFmtId")
            if nid:
                try:
                    m.setdefault(int(nid), i)
                except ValueError:
                    pass
    return m

def _grand_caption(contents, table_path):
    t = ET.fromstring(contents[table_path])
    return t.get("grandTotalCaption") or "总计"

def _refresh_preview(path, pivot_name, pivot_sheet=None, clear_ref=None, contents=None):
    """Rewrite the static preview cells from current layout x latest source.

    Called internally by both sync and update so the visible pivot area always
    reflects the current layout and data (no openpyxl, so existing pivot parts
    are left untouched). ``clear_ref`` optionally overrides the region to clear.
    """
    old_info = _select_pivot(path, pivot_name, pivot_sheet)
    if contents is None:
        with zipfile.ZipFile(path) as zin:
            contents = {n: zin.read(n) for n in zin.namelist()}
    # Read the proposed layout without publishing it; collision checks must
    # still use the original occupied area until the final write succeeds.
    info = _select_pivot(path, pivot_name, pivot_sheet, contents=contents)
    source_sheet, source_range = info["source_sheet"], info["source_range"]
    headers, rows = _read_source_rows(path, source_sheet, source_range)
    header_map = {str(h): i for i, h in enumerate(headers)}
    row_fields = info["row_fields"]
    column_fields = [f for f in info["column_fields"] if f != "__data__"]
    data = info["data_fields"]
    value_fields = [d["field"] for d in data]
    _agg_rev = {"sum": "sum", "count": "count", "count_nums": "count_nums", "countNums": "count_nums",
                "average": "average", "max": "max", "min": "min", "product": "product",
                "stdev": "stdev", "stdDev": "stdev", "var": "var"}
    aggregations = [_agg_rev.get(d["aggregation"], "sum") for d in data]
    value_captions = [d["name"] for d in data]
    value_numfmt = [d["number_format_id"] for d in data]
    page_filters = info["page_filters"]
    result = _aggregate(rows, headers, header_map, row_fields, column_fields, value_fields, aggregations, page_filters=page_filters)
    table_path = info["table_part"]
    cache_path = _cache_parts(contents, table_path)[0]
    order = _read_display_order(contents, table_path, cache_path, row_fields)
    if order:
        seen = set(result["rows"])
        ordered = [k for k in order if k in seen]
        ordered += [k for k in result["rows"] if k not in set(order)]
        result["rows"] = ordered
    grand = _grand_caption(contents, table_path)
    grid, _out_rows, _out_cols, vkeys = _display_grid(result, row_fields, column_fields, value_fields, aggregations, info["row_grand"], info["column_grand"], value_captions, grand, page_fields=info.get("page_fields", []), page_filters=page_filters)
    fmt_s_map = _styles_fmt_map(contents)
    clear = clear_ref or _existing_pivot_area(old_info)
    top = _top_left(info["location"])
    start_col, start_row = _parse_cell_ref(top)
    new_ref = f"{top}:{_col_letter(start_col + _out_cols - 1)}{start_row + _out_rows - 1}"
    _validate_pivot_expansion(path, contents, old_info, _occupied_pivot_ref(new_ref, info["page_fields"]))
    table = ET.fromstring(contents[table_path])
    table.find("m:location", NS).set("ref", new_ref)
    contents[table_path] = ET.tostring(table, encoding="utf-8", xml_declaration=True)
    _rewrite_sheet_display(contents, _sheet_path(contents, info["sheet"]), clear, top, grid, vkeys, value_numfmt, fmt_s_map)
    _atomic_zip_write(path, contents)

def _parse_a1_range(value: str):
    m = re.fullmatch(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", value.replace("$", "").upper())
    if not m:
        raise PivotError(f"invalid A1 range: {value}")
    from openpyxl.utils import column_index_from_string
    c1, r1, c2, r2 = m.groups()
    return column_index_from_string(c1), int(r1), column_index_from_string(c2), int(r2)


def _top_left(ref: str) -> str:
    return ref.split(":", 1)[0] if ref else "A3"


def _preview_ref(location, result, row_fields, column_fields, value_fields, row_grand, column_grand):
    from openpyxl.utils.cell import coordinate_from_string, column_index_from_string
    col, row = coordinate_from_string(location.upper())
    start = column_index_from_string(col)
    value_count = len(value_fields)
    col_width = len(column_fields)
    # 多值+有列时列方向含小计列（非最内层组数 × 值字段数），与 location 一致。
    if col_width > 1 and value_count > 1:
        _n_groups = sum(len({c[:_lv + 1] for c in result["cols"]}) for _lv in range(col_width - 1))
        cols = len(result["cols"]) * value_count + _n_groups * value_count
    else:
        cols = len(result["cols"]) * value_count
    cols += len(row_fields) + (value_count if column_grand else 0)
    # Even without a column axis the preview has a dedicated header row.
    rows = len(result["rows"]) + 3 + max(1, len(column_fields)) + (1 if row_grand else 0)
    return f"{location.upper()}:{_col_letter(start + cols - 1)}{int(row) + rows - 3}"


def _occupied_pivot_ref(location, page_fields):
    left, top, right, bottom = _parse_a1_range(location)
    if page_fields:
        top = max(1, top - len(page_fields) - 1)
        right = max(right, left + 1)
    return f"{_col_letter(left)}{top}:{_col_letter(right)}{bottom}"


def _existing_pivot_area(info):
    left, top, right, bottom = _parse_a1_range(info["location"])
    if not any(field != "__data__" for field in info["column_fields"]):
        # Without column groups the width is fixed by the fields. Old refreshes
        # claimed an extra column; its contents must not become pivot-owned.
        value_columns = len(info["data_fields"]) * (2 if info["column_grand"] else 1)
        width = max(1, len(info["row_fields"]) + value_columns)
        right = min(right, left + width - 1)
    return _occupied_pivot_ref(
        f"{_col_letter(left)}{top}:{_col_letter(right)}{bottom}", info["page_fields"])


def _validate_pivot_expansion(path, contents, info, new_area):
    if info["sheet"] == info["source_sheet"] and _ranges_overlap(new_area, info["source_range"]):
        raise PivotError("pivot layout overlaps source range")
    for other in inspect_pivot_tables(path):
        if other["sheet"] == info["sheet"] and other["table_part"] != info["table_part"]:
            if _ranges_overlap(new_area, _occupied_pivot_ref(other["location"], other["page_fields"])):
                raise PivotError(f"pivot layout overlaps existing pivot table: {other['name']}")
    old_area = _existing_pivot_area(info)
    sheet = ET.fromstring(contents[_sheet_path(contents, info["sheet"])])
    for cell in sheet.iter(f"{{{MAIN_NS}}}c"):
        ref = cell.get("r")
        if not ref:
            continue
        point = f"{ref}:{ref}"
        if _ranges_overlap(new_area, point) and not _ranges_overlap(old_area, point):
            if cell.find("m:f", NS) is not None or _cell_value(cell, contents) is not None:
                raise PivotError(f"pivot layout contains existing cell content: {ref}")


def _pivot_style_display(name):
    match = re.fullmatch(r"PivotStyle(Light|Medium|Dark)(\d+)", name)
    if match is None:
        return name
    family = {"Light": "浅色", "Medium": "中等深浅", "Dark": "深色"}[match[1]]
    return f"透视表样式{family} {match[2]}"


def _saved_color_description(color):
    if "rgb" in color:
        label = f"#{color['rgb'][-6:].upper()}"
    elif "theme" in color:
        label = f"主题色索引 {color['theme']}"
    elif "indexed" in color:
        label = f"调色板索引 {color['indexed']}"
    else:
        label = "自动颜色"
    if "tint" in color:
        label += f"，色调 {color['tint']}"
    return label


def _pivot_style_details(contents, table):
    style = table.find("m:pivotTableStyleInfo", NS)
    flags = {
        "showRowHeaders": "行标题样式",
        "showColHeaders": "列标题样式",
        "showRowStripes": "交替行条纹",
        "showColStripes": "交替列条纹",
        "showLastColumn": "末列强调",
    }
    options = {label: style is not None and style.get(key, "0") in {"1", "true"}
               for key, label in flags.items()}
    result = {"options": options, "elements": [],
              "description": "，".join(f"{label}{'开启' if enabled else '关闭'}"
                                     for label, enabled in options.items()),
              "color_status": "unresolved"}
    if style is None or "xl/styles.xml" not in contents:
        result["color_note"] = "文件未保存可解析的透视表样式定义"
        return result
    styles = ET.fromstring(contents["xl/styles.xml"])
    definition = next((item for item in styles.findall("m:tableStyles/m:tableStyle", NS)
                       if item.get("name") == style.get("name")), None)
    if definition is None:
        result["color_note"] = "文件仅保存样式名称，具体颜色由查看器的内置样式及工作簿主题决定"
        return result
    labels = {"wholeTable": "整表", "headerRow": "表头行", "totalRow": "总计行",
              "firstColumn": "首列", "lastColumn": "末列",
              "firstRowStripe": "第一行条纹", "secondRowStripe": "第二行条纹",
              "firstColumnStripe": "第一列条纹", "secondColumnStripe": "第二列条纹"}
    formats = styles.findall("m:dxfs/m:dxf", NS)
    for element in definition.findall("m:tableStyleElement", NS):
        try:
            index = int(element.get("dxfId", "-1"))
        except ValueError:
            continue
        if not 0 <= index < len(formats):
            continue
        fmt = formats[index]
        item = {"type": element.get("type", ""),
                "label": labels.get(element.get("type"), element.get("type", ""))}
        for key, xpath in (("font_color", "m:font/m:color"),
                           ("fill_color", "m:fill/m:patternFill/m:fgColor")):
            color = fmt.find(xpath, NS)
            if color is not None:
                item[key] = dict(color.attrib)
        font = fmt.find("m:font", NS)
        if font is not None:
            item["font"] = {child.tag.rsplit("}", 1)[-1]: dict(child.attrib) for child in font}
        border = fmt.find("m:border", NS)
        if border is not None:
            item["borders"] = {
                child.tag.rsplit("}", 1)[-1]: {
                    "style": child.get("style"),
                    "color": dict(child.find("m:color", NS).attrib)
                    if child.find("m:color", NS) is not None else None,
                } for child in border if child.get("style")
            }
        description = [item["label"]]
        for key, label in (("fill_color", "背景色"), ("font_color", "文字颜色")):
            if key in item:
                description.append(f"{label} {_saved_color_description(item[key])}")
        if font is not None:
            for key, label in (("b", "粗体"), ("i", "斜体")):
                toggle = font.find(f"m:{key}", NS)
                if toggle is not None and toggle.get("val", "1") in {"1", "true"}:
                    description.append(label)
        sides = {"left": "左", "right": "右", "top": "上", "bottom": "下"}
        lines = {"thin": "细实线", "medium": "中实线", "thick": "粗实线",
                 "double": "双线", "dashed": "虚线", "dotted": "点线",
                 "hair": "发丝线", "dashDot": "点划线", "dashDotDot": "双点划线"}
        for side, settings in item.get("borders", {}).items():
            line = f"{sides.get(side, side)}边框 {lines.get(settings['style'], settings['style'])}"
            if settings["color"]:
                line += f"（{_saved_color_description(settings['color'])}）"
            description.append(line)
        item["description"] = "，".join(description)
        result["elements"].append(item)
    result["color_status"] = "definition_available"
    result["color_note"] = "配色来自文件内的样式定义；theme、indexed 和 tint 值需按主题及调色板解释"
    return result


def _ranges_overlap(a, b):
    if not a or not b:
        return False
    try:
        ac1, ar1, ac2, ar2 = _parse_a1_range(a)
        bc1, br1, bc2, br2 = _parse_a1_range(b)
    except PivotError:
        return True
    return not (ac2 < bc1 or bc2 < ac1 or ar2 < br1 or br2 < ar1)


def _inject_pivot_parts(plain, output, source_sheet, source_range,
                        pivot_sheet, row_fields, column_fields, value_fields,
                        headers, rows, result, aggregations, row_grand, column_grand, number_format, value_number_formats, table_style, page_fields, grand_total_name, value_captions, row_layout, subtotal_location, merge_labels, pivot_name, pivot_location, page_filters=None, sort_by=None, sort_order="descending"):
    with zipfile.ZipFile(plain) as zin:
        names = zin.namelist()
        contents = {n: zin.read(n) for n in names}
    cache_num = _next_part_number(contents, "xl/pivotCache/pivotCacheDefinition")
    table_num = _next_part_number(contents, "xl/pivotTables/pivotTable")
    cache_def = _build_cache_definition(source_sheet, source_range, headers, rows)
    records = _build_cache_records(headers, rows)

    pivot = _build_pivot_definition(pivot_sheet, headers, rows, result, row_fields, column_fields, value_fields, aggregations, row_grand, column_grand, number_format, value_number_formats, table_style, page_fields, grand_total_name, value_captions, row_layout, subtotal_location, merge_labels, pivot_name, pivot_location, page_filters, sort_by, sort_order)
    pivot.set("cacheId", str(cache_num - 1))
    _apply_custom_numfmts(contents, pivot, number_format, value_number_formats, value_fields)

    def render(root):
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)

    cache_path = f"xl/pivotCache/pivotCacheDefinition{cache_num}.xml"
    records_path = f"xl/pivotCache/pivotCacheRecords{cache_num}.xml"
    table_path = f"xl/pivotTables/pivotTable{table_num}.xml"
    contents[cache_path] = render(cache_def)
    contents[records_path] = render(records)
    contents[table_path] = render(pivot)
    contents[f"xl/pivotCache/_rels/pivotCacheDefinition{cache_num}.xml.rels"] = _cache_rels(cache_num)
    contents[f"xl/pivotTables/_rels/pivotTable{table_num}.xml.rels"] = _table_rels(cache_num)
    contents = _wire_relationships(contents, pivot_sheet, cache_path, cache_num, table_path)
    contents = _wire_content_types(contents, cache_num, table_num)
    # 统一重建文件内所有缓存（含源文件自带的旧缓存）：把可能存在的
    # count="0" 空 sharedItems 字段重写为 WPS 期望的无 sharedItems 空
    # cacheField，避免 WPS 首次刷新缓存报“无法从磁盘内获取数据透视表的源数据”。
    _sync_cache_to_source(contents)
    _atomic_zip_write(output, contents)


def _register_custom_numfmts(contents, formats):
    """Register custom number formats in xl/styles.xml; return {format: id}.

    Built-in ids stay as-is; custom codes (e.g. ¥#,##0) get a fresh id
    (>= 164) in the numFmts block. Only formats missing from the file are
    added, so repeated pivots reuse the same id.
    """
    mapping = {}
    if not formats:
        return mapping
    styles_part = "xl/styles.xml"
    if styles_part not in contents:
        return mapping
    root = ET.fromstring(contents[styles_part])
    existing = {}
    numfmts_node = root.find("m:numFmts", NS)
    if numfmts_node is not None:
        for node in numfmts_node.findall("m:numFmt", NS):
            code = node.get("formatCode") or ""
            try:
                existing[code] = int(node.get("numFmtId", "0"))
            except ValueError:
                existing[code] = 0
    builtin = {code: fid for code, fid in _NUMFMT_IDS.items()}
    next_id = 164
    used_ids = set(existing.values())
    if numfmts_node is not None:
        for node in numfmts_node.findall("m:numFmt", NS):
            try:
                used_ids.add(int(node.get("numFmtId", "0")))
            except ValueError:
                pass
    while next_id in used_ids:
        next_id += 1
    changed = False
    for code in formats:
        if not code:
            continue
        if code in existing:
            mapping[code] = existing[code]
            continue
        if code in builtin:
            mapping[code] = builtin[code]
            continue
        if numfmts_node is None:
            numfmts_node = ET.Element(f"{{{MAIN_NS}}}numFmts")
            root.insert(0, numfmts_node)
        ET.SubElement(numfmts_node, f"{{{MAIN_NS}}}numFmt", {"numFmtId": str(next_id), "formatCode": code})
        mapping[code] = next_id
        used_ids.add(next_id)
        next_id += 1
        changed = True
    if changed:
        if numfmts_node is not None:
            numfmts_node.set("count", str(len(numfmts_node.findall("m:numFmt", NS))))
        contents[styles_part] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return mapping

def _apply_custom_numfmts(contents, pivot_root, number_format, value_number_formats, value_fields):
    """Point dataField numFmtId at real ids for custom formats."""
    formats = []
    if value_number_formats:
        formats.extend([f for f in value_number_formats if f])
    elif number_format:
        formats.append(number_format)
    if not formats:
        return
    mapping = _register_custom_numfmts(contents, formats)
    if not mapping:
        return
    dfs = pivot_root.findall("m:dataFields/m:dataField", NS)
    for i, field in enumerate(dfs):
        code = None
        if value_number_formats and i < len(value_number_formats):
            code = value_number_formats[i]
        elif number_format:
            code = number_format
        if code and code in mapping:
            field.set("numFmtId", str(mapping[code]))

def _hidden_page_filters(table, cache, cache_fields):
    """Derive multi-item page filters from h="1" markers on pivotField items."""
    result = {}
    page_nodes = {int(f.get("fld", "-1")): f for f in table.findall("m:pageFields/m:pageField", NS)}
    if not page_nodes:
        return result
    cache_field_nodes = cache.findall("m:cacheFields/m:cacheField", NS)
    for idx, field in enumerate(table.findall("m:pivotFields/m:pivotField", NS)):
        if idx not in page_nodes or page_nodes[idx].get("item") is not None:
            continue
        if idx >= len(cache_field_nodes):
            continue
        shared = cache_field_nodes[idx].find("m:sharedItems", NS)
        if shared is None:
            continue
        entries = list(shared)
        hidden = {int(i.get("x", "-1")) for i in field.findall("m:items/m:item", NS) if i.get("h") == "1"}
        if not hidden:
            continue
        selected = [entries[n].get("v") for n in range(len(entries)) if n not in hidden]
        if 0 < len(selected) < len(entries):
            result[cache_fields[idx]] = selected
    return result

def _shared_item_label(cache_root, field_idx, item_idx):
    """Return the sharedItems label at item_idx for a cache field."""
    fields = cache_root.findall("m:cacheFields/m:cacheField", NS)
    if not (0 <= field_idx < len(fields)):
        return f"item[{item_idx}]"
    shared = fields[field_idx].find("m:sharedItems", NS)
    if shared is None:
        return f"item[{item_idx}]"
    entries = list(shared)
    if 0 <= item_idx < len(entries):
        return entries[item_idx].get("v", f"item[{item_idx}]")
    return f"item[{item_idx}]"

def _field_values(rows, width):
    return [list(OrderedDict((row[i], None) for row in rows if row[i] is not None)) for i in range(width)]


_TEXT_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _detect_text_date_columns(headers, rows):
    """返回源数据中‘文本日期’列的列索引。

    Excel/WPS 透视表要求日期字段对应的源数据必须是真正的日期值；若源数据
    日期列是文本（如 inlineStr 或 shared string 的 '2024-01-01'），透视表缓存
    会按字符串（s 类型）生成，Excel 打开时发现与期望的日期类型不符，报
    “已修复的记录: pivotCacheDefinition*”。

    此函数识别列名带“日期/date”且绝大多数值匹配 YYYY-MM-DD 的列，返回其索引；
    调用方据此把该列转成真正的 date 对象（缓存生成 d 类型）并同步源数据。
    """
    date_cols = []
    for i, header in enumerate(headers):
        col_vals = [r[i] for r in rows if r[i] is not None]
        if not col_vals:
            continue
        matches = sum(1 for v in col_vals if isinstance(v, str) and _TEXT_DATE_RE.match(v))
        if not matches:
            continue
        ratio = matches / len(col_vals)
        header_str = str(header)
        is_date_name = ("日期" in header_str) or ("date" in header_str.lower())
        if is_date_name and ratio >= 0.7:
            date_cols.append(i)
        elif ratio >= 0.9:
            date_cols.append(i)
    return date_cols


def _convert_text_date_columns(wb, source_sheet, headers, rows, date_cols, source_range):
    """把文本日期列转为真正的 date：改写 rows（缓存生成 d 类型）并同步源数据
    sheet 对应单元格为日期值 + yyyy-mm-dd 格式。不改动用户原始文件，只改
    生成时所在的工作簿副本。"""
    if not date_cols:
        return
    min_col, min_row, max_col, max_row = _parse_a1_range(source_range)
    ws = wb[source_sheet]
    for i in date_cols:
        col = min_col + i
        for j, row in enumerate(rows):
            v = row[i]
            if isinstance(v, str) and _TEXT_DATE_RE.match(v):
                try:
                    d = date.fromisoformat(v)
                except ValueError:
                    continue
                row[i] = d
                cell = ws.cell(min_row + 1 + j, col)
                cell.value = d
                cell.number_format = "yyyy-mm-dd"


def _parse_solution_key(key):
    """Extract 'Sheet!Cell' location from a formulas solution key.

    Keys look like: "'[file.xlsx]Sheet1'!B2"; returns "Sheet1!B2" or None.
    """
    m = re.search(r"\](.+?)'!([A-Z]+\d+)$", key)
    if m:
        return f"{m.group(1)}!{m.group(2)}"
    return None


def _detect_uncalculated_formula_cols(contents, sheet_name, ref, rows):
    """返回源范围内‘含公式但结果未缓存（<v> 为空）’且解析结果全空的列索引。

    判断依据：该列在数据行中存在公式单元格（<f>），且 rows 中该列全空。
    """
    sheet_path = _sheet_path(contents, sheet_name)
    root = ET.fromstring(contents[sheet_path])
    min_col, min_row, max_col, max_row = _parse_a1_range(ref)
    width = max_col - min_col + 1
    formula_count = [0] * width
    for c in root.iter(f"{{{MAIN_NS}}}c"):
        r = c.get("r")
        if not r:
            continue
        mt = re.match(r"^([A-Z]+)(\d+)$", r)
        if not mt:
            continue
        col_letter, row_num = mt.group(1), int(mt.group(2))
        if not (min_row < row_num <= max_row):
            continue
        col_idx = _col_index(col_letter) - min_col
        if not (0 <= col_idx < width):
            continue
        if c.find(f"{{{MAIN_NS}}}f") is not None:
            formula_count[col_idx] += 1
    unc = []
    for i in range(width):
        col_empty = all(j >= len(row) or row[i] is None for j, row in enumerate(rows))
        if col_empty and formula_count[i] > 0:
            unc.append(i)
    return unc


def _resolve_formula_col_values(src_path, source_sheet, ref, col_idxs):
    """用 formulas 库对源文件求值，返回 {col_idx: {row_offset: value}}。

    仅取目标列中数据行范围的公式单元格解；求值失败或库缺失时返回空 dict。
    """
    if not col_idxs:
        return {}
    try:
        import formulas
    except Exception:
        return {}
    try:
        model = formulas.ExcelModel().loads(str(src_path)).finish()
        solution = model.calculate()
    except Exception:
        return {}
    min_col, min_row, max_col, max_row = _parse_a1_range(ref)
    col_letters = {_col_letter(min_col + i): i for i in col_idxs}
    out = {i: {} for i in col_idxs}
    try:
        import numpy as np
    except Exception:
        np = None
    for key, ranges_obj in solution.items():
        loc = _parse_solution_key(key)
        if not loc:
            continue
        sheet_name, cell_ref = loc.split("!", 1)
        if sheet_name != source_sheet:
            continue
        mt = re.match(r"^([A-Z]+)(\d+)$", cell_ref)
        if not mt:
            continue
        col_idx = col_letters.get(mt.group(1))
        if col_idx is None:
            continue
        row_num = int(mt.group(2))
        if not (min_row < row_num <= max_row):
            continue
        row_offset = row_num - (min_row + 1)
        if row_offset < 0:
            continue
        try:
            vals = list(np.asarray(ranges_obj.value).flat) if np is not None else [ranges_obj.value]
        except Exception:
            vals = []
        if len(vals) != 1:
            continue
        v = vals[0]
        try:
            native = v.item() if hasattr(v, "item") else v
        except Exception:
            native = v
        if isinstance(native, (int, float, str, bool)):
            out[col_idx][row_offset] = native
    return out


def _resolve_source_formula_cols(contents, src_path, source_sheet, source_range, headers, rows):
    """检测并求值‘公式但结果未缓存’的列，把结果填回 rows，并返回供后续注入用。

    返回值形如 {col_idx: {row_offset: value}}；无此类列或求值失败返回空 dict。
    """
    unc = _detect_uncalculated_formula_cols(contents, source_sheet, source_range, rows)
    vals = _resolve_formula_col_values(src_path, source_sheet, source_range, unc)
    for i, rowmap in vals.items():
        for off, v in rowmap.items():
            if off < len(rows) and v is not None:
                rows[off][i] = v
    return vals


def _inject_formula_cached_values(path, source_sheet, source_range, col_values):
    """把公式列计算结果写入 xlsx 中对应公式单元格的 <v> 缓存（保留 <f> 公式）。

    这样后续重建缓存时能读到公式结果，避免该列被判为空 sharedItems 而报错。
    """
    if not col_values:
        return
    path = Path(path)
    with zipfile.ZipFile(path) as zin:
        contents = {n: zin.read(n) for n in zin.namelist()}
    sheet_path = _sheet_path(contents, source_sheet)
    if sheet_path not in contents:
        return
    min_col, min_row, max_col, max_row = _parse_a1_range(source_range)
    col_letters = {_col_letter(min_col + i): i for i in col_values}
    root = ET.fromstring(contents[sheet_path])
    sheet_data = root.find(f"{{{MAIN_NS}}}sheetData")
    modified = False
    if sheet_data is not None:
        for row_el in sheet_data.findall(f"{{{MAIN_NS}}}row"):
            for cell_el in row_el.findall(f"{{{MAIN_NS}}}c"):
                r = cell_el.get("r")
                if not r:
                    continue
                mt = re.match(r"^([A-Z]+)(\d+)$", r)
                if not mt:
                    continue
                col_idx = col_letters.get(mt.group(1))
                if col_idx is None:
                    continue
                row_num = int(mt.group(2))
                if not (min_row < row_num <= max_row):
                    continue
                row_offset = row_num - (min_row + 1)
                if row_offset < 0:
                    continue
                if cell_el.find(f"{{{MAIN_NS}}}f") is None:
                    continue
                val = col_values[col_idx].get(row_offset)
                if val is None:
                    continue
                v_el = cell_el.find(f"{{{MAIN_NS}}}v")
                if v_el is None:
                    v_el = ET.SubElement(cell_el, f"{{{MAIN_NS}}}v")
                if isinstance(val, bool):
                    cell_el.set("t", "b")
                    v_el.text = "1" if val else "0"
                elif isinstance(val, str):
                    cell_el.set("t", "str")
                    v_el.text = val
                else:
                    if "t" in cell_el.attrib:
                        del cell_el.attrib["t"]
                    v_el.text = str(float(val))
                modified = True
    if modified:
        contents[sheet_path] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for name, data in contents.items():
                zout.writestr(name, data)
        tmp.replace(path)


def _build_cache_definition(source_sheet, source_range, headers, rows):
    root = ET.Element(f"{{{MAIN_NS}}}pivotCacheDefinition", {
        f"{{{REL_NS}}}id": "rId1", "refreshedVersion": "5", "recordCount": str(len(rows)),
    })
    source = ET.SubElement(ET.SubElement(root, f"{{{MAIN_NS}}}cacheSource", {"type": "worksheet"}),
                           f"{{{MAIN_NS}}}worksheetSource", {"ref": source_range, "sheet": source_sheet})
    fields = ET.SubElement(root, f"{{{MAIN_NS}}}cacheFields", {"count": str(len(headers))})
    _widths = _field_values(rows, len(headers))
    for header, values in zip(headers, _widths):
        field = ET.SubElement(fields, f"{{{MAIN_NS}}}cacheField", {"name": str(header), "numFmtId": "0"})
        if not values:
            # 全空列：WPS 期望空 cacheField（不含 sharedItems 子元素）。
            # 若生成 count="0" 的空 sharedItems，WPS 首次刷新缓存会报
            # “Et 无法从磁盘内获取数据透视表的源数据”（重复操作才正常）。
            # cacheFields 总数仍按全部列计数，字段索引不变，不影响 pivot 定义。
            continue
        shared = ET.SubElement(field, f"{{{MAIN_NS}}}sharedItems", {"count": str(len(values))})
        tags = set()
        all_int = True
        for value in values:
            tag = "d" if isinstance(value, (date, datetime)) else "n" if isinstance(value, (int, float)) and not isinstance(value, bool) else "s"
            tags.add(tag)
            # containsInteger 仅当该字段所有数值均为整数（不含小数）时为 1
            if tag == "n" and isinstance(value, float) and value != int(value):
                all_int = False
            ET.SubElement(shared, f"{{{MAIN_NS}}}{tag}", {"v": _xml_value(value)})
        # 类型声明属性：对齐 Excel 原生缓存（含 containsDate/containsNumber 等），
        # 缺失时 Excel/WPS 会认为缓存字段类型声明不完整而触发“已修复的记录”。
        if tags == {"d"}:
            shared.set("containsSemiMixedTypes", "0")
            shared.set("containsDate", "1")
            shared.set("containsString", "0")
        elif tags == {"n"}:
            shared.set("containsSemiMixedTypes", "0")
            shared.set("containsString", "0")
            shared.set("containsNumber", "1")
            if all_int:
                shared.set("containsInteger", "1")
        elif tags == {"s"}:
            pass  # 纯文本保持 count 即可（权威范本如此）
        else:
            shared.set("containsSemiMixedTypes", "1")
    return root


def _build_cache_records(headers, rows):
    records = ET.Element(f"{{{MAIN_NS}}}pivotCacheRecords", {"count": str(len(rows))})
    widths = _field_values(rows, len(headers))
    value_maps = [{v: i for i, v in enumerate(vals)} for vals in widths]
    for row in rows:
        rec = ET.SubElement(records, f"{{{MAIN_NS}}}r")
        for i, value in enumerate(row):
            if not widths[i]:
                # 全空列在缓存中无 sharedItems，records 亦不写对应 x
                continue
            ET.SubElement(rec, f"{{{MAIN_NS}}}x", {"v": str(value_maps[i].get(value, 0))})
    return records


def _build_pivot_definition(pivot_sheet, headers, rows, result, row_fields, column_fields, value_fields, aggregations, row_grand, column_grand, number_format, value_number_formats, table_style, page_fields, grand_total_name, value_captions, row_layout, subtotal_location, merge_labels, pivot_name=None, pivot_location="A5", page_filters=None, sort_by=None, sort_order="descending"):
    row_indices = [headers.index(field) for field in row_fields]
    col_indices, value_indices = [headers.index(field) for field in column_fields], [headers.index(field) for field in value_fields]
    page_indices = [headers.index(field) for field in page_fields]
    values = _field_values(rows, len(headers))
    selections = _normalize_page_filters(page_filters)
    captions = (value_captions or [f"{_AGG_CAPTION[a]}:{f}" for f, a in zip(value_fields, aggregations)])
    compact = "1" if row_layout == "compact" else "0"
    root = ET.Element(f"{{{MAIN_NS}}}pivotTableDefinition", {
        "name": pivot_name or f"{pivot_sheet}1", "cacheId": "0", "dataCaption": "值",
        # 对齐 ET/权威范本：显式声明刷新时是否重新套用各类格式。缺省时 WPS 对
        # 表头样式的套用判定不完整，导致部分值字段列（如"求和项:数量"）丢失填充。
        "applyNumberFormats": "0", "applyBorderFormats": "0", "applyFontFormats": "0",
        "applyPatternFormats": "0", "applyAlignmentFormats": "0", "applyWidthHeightFormats": "1",
        "updatedVersion": "5", "showItems": "0", "compact": compact, "outline": "1" if row_layout != "compact" else "0", "grandTotalCaption": grand_total_name,
        "outlineData": "1" if row_layout == "outline" else "0", "gridDropZones": "1", "showDrill": "1",
        "mergeItem": "1" if merge_labels else "0",
        "rowGrandTotals": "1" if row_grand else "0", "colGrandTotals": "1" if column_grand else "0",
        # 与原生一致的交互/下拉/筛选相关属性
        "showDataDropDown": "1", "showDropZones": "1", "showHeaders": "1",
        # 对齐 WPS 原生参考：useAutoFormatting=1 + autoFormatId=1 时 WPS 会给值区域
        # （含多值字段的每个数据块）套用内置自动格式；写 0 会导致值字段列无样式。
        "useAutoFormatting": "1", "autoFormatId": "1", "preserveFormatting": "1",
        # compactData 控制数据区是否紧凑：compact 布局=1，outline/tabular=0（原生为 0）
        "compactData": compact,
        "fieldListSortAscending": "0", "visualTotals": "1", "showMissing": "1",
    })
    value_count = len(value_fields)
    col_width = len(column_fields)
    # 表头行数（对齐 WPS 原生）：无列=2 行；有列=第1行(值/值标题+列字段名)
    # + 值字段名行(多值) + 各级列取值行，即多值 col_width+2 / 单值 col_width+1。
    # 参考（2值×2列字段）：firstDataRow=4；ET 场景3（2值×1列）：3。
    if col_width == 0:
        _header_rows = 2
    else:
        _header_rows = col_width + (2 if value_count > 1 else 1)
    # 多值+多级列字段时列方向含小计列：非叶组前缀数（按各级去重前缀计）。
    if col_width > 1 and value_count > 1:
        _n_groups = sum(len({c[:_lv + 1] for c in result["cols"]}) for _lv in range(col_width - 1))
        _data_cols = len(result["cols"]) * value_count + _n_groups * value_count
    else:
        _data_cols = len(result["cols"]) * value_count
    out_rows = len(result["rows"]) + _header_rows + 2 + (1 if row_grand else 0)
    out_cols = _data_cols + len(row_fields) + (value_count if column_grand else 0)
    from openpyxl.utils.cell import coordinate_from_string, column_index_from_string
    start_col, start_row = coordinate_from_string(pivot_location.upper())
    start_col_idx = column_index_from_string(start_col)
    end_col = _col_letter(start_col_idx + out_cols - 1)
    end_row = int(start_row) + out_rows - 3
    # 对齐 ET：无列单值表头上方多一行值字段名（firstHeaderRow=2）；
    # 其余场景表头从首行开始（firstHeaderRow=1）、数据紧随表头（firstDataRow=表头行数）。
    _fhr = "2" if (col_width == 0 and value_count == 1) else "1"
    _fdr = str(_header_rows)
    ET.SubElement(root, f"{{{MAIN_NS}}}location", {"ref": f"{pivot_location.upper()}:{end_col}{end_row}", "firstHeaderRow": _fhr, "firstDataRow": _fdr, "firstDataCol": "1"})
    # Manual sort: for a single row field, mirror the sorted row order into the
    # pivotField items (cache-index sequence). Together with the rowItems order
    # this forms a complete manual sort that a WPS/Excel refresh preserves
    # without needing the openpyxl-incompatible sortType attribute.
    sort_row_reorder = None
    if sort_by is not None and len(row_indices) == 1:
        ri = row_indices[0]
        try:
            sort_row_reorder = [values[ri].index(k[0]) for k in result["rows"]]
        except (ValueError, IndexError):
            sort_row_reorder = None
    pfields = ET.SubElement(root, f"{{{MAIN_NS}}}pivotFields", {"count": str(len(headers))})
    for i, vals in enumerate(values):
        is_axis = i in row_indices or i in col_indices or i in page_indices
        attrs = {"compact": "0", "showAll": "0", "includeNewItemsInFilter": "1"}
        if i in row_indices: attrs["axis"] = "axisRow"
        if i in row_indices: attrs["subtotalTop"] = "1" if subtotal_location == "top" else "0"
        if i in col_indices: attrs["axis"] = "axisCol"
        if i in value_indices: attrs["dataField"] = "1"
        if i in page_indices: attrs["axis"] = "axisPage"
        # 仅 axis 字段（行/列/页）标题旁可下拉筛选（对齐 ET：值字段无筛选器）；值字段属性保持精简
        if is_axis:
            attrs["dragToRow"] = "1"; attrs["dragToCol"] = "1"; attrs["dragToPage"] = "1"
            attrs["dragToData"] = "1"; attrs["dragOff"] = "1"; attrs["showDropDowns"] = "1"
            attrs["itemPageCount"] = "10"; attrs["defaultSubtotal"] = "1"; attrs["topAutoShow"] = "1"
        field = ET.SubElement(pfields, f"{{{MAIN_NS}}}pivotField", attrs)
        items = ET.SubElement(field, f"{{{MAIN_NS}}}items", {"count": str(len(vals) + 1)})
        # page-field item selection: unselected items get h="1" (hidden)
        field_header = headers[i]
        selected = selections.get(field_header)
        x_order = sort_row_reorder if (sort_row_reorder and i == row_indices[0]) else None
        for n in (x_order if x_order is not None else range(len(vals))):
            val = vals[n]
            item_attrs = {"x": str(n)}
            if selected is not None and not _matches_filter(val, selected):
                item_attrs["h"] = "1"
            ET.SubElement(items, f"{{{MAIN_NS}}}item", item_attrs)
        ET.SubElement(items, f"{{{MAIN_NS}}}item", {"t": "default"})
    if page_indices:
        pf = ET.SubElement(root, f"{{{MAIN_NS}}}pageFields", {"count": str(len(page_indices))})
        for page_idx in page_indices:
            field_header = headers[page_idx]
            page_attrs = {"fld": str(page_idx), "hier": "0"}
            wanted = selections.get(field_header)
            if wanted and len(wanted) == 1:
                vals = values[page_idx]
                for _n, _val in enumerate(vals):
                    if _matches_filter(_val, wanted):
                        # single selection: point at the sharedItems index;
                        # multi-selection is encoded solely by h="1" markers on
                        # the pivotField items (pageField omits the item attr,
                        # shown as "(multiple items)" in the filter UI)
                        page_attrs["item"] = str(_n)
                        break
            ET.SubElement(pf, f"{{{MAIN_NS}}}pageField", page_attrs)
    rf = ET.SubElement(root, f"{{{MAIN_NS}}}rowFields", {"count": str(len(row_indices))})
    for row_idx in row_indices:
        ET.SubElement(rf, f"{{{MAIN_NS}}}field", {"x": str(row_idx)})
    ri_count = len(result["rows"]) + (1 if row_grand else 0)
    ri = ET.SubElement(root, f"{{{MAIN_NS}}}rowItems", {"count": str(ri_count)})
    row_maps = [{v: i for i, v in enumerate(vals)} for vals in values]
    for row_key in result["rows"]:
        item = ET.SubElement(ri, f"{{{MAIN_NS}}}i")
        for field_idx, field_value in zip(row_indices, row_key):
            ET.SubElement(item, f"{{{MAIN_NS}}}x", {"v": str(row_maps[field_idx].get(field_value, 0))})
    if row_grand:
        grand = ET.SubElement(ri, f"{{{MAIN_NS}}}i", {"t": "grand"})
        for _ in row_indices:
            ET.SubElement(grand, f"{{{MAIN_NS}}}x")
    # 对齐 WPS 原生（参考: 销售数据透视表.xlsx）：多值时值轴(-2)放在 colFields
    # 最外层，列字段在内层；这样筛选器落在列字段上，列方向按值分块展开。
    cf = ET.SubElement(root, f"{{{MAIN_NS}}}colFields", {"count": str(len(col_indices) + (1 if value_count > 1 else 0))})
    if value_count > 1:
        ET.SubElement(cf, f"{{{MAIN_NS}}}field", {"x": "-2"})
    for col_idx in col_indices:
        ET.SubElement(cf, f"{{{MAIN_NS}}}field", {"x": str(col_idx)})
    ci = ET.SubElement(root, f"{{{MAIN_NS}}}colItems", {"count": "0"})
    col_maps = [{v: i for i, v in enumerate(vals)} for vals in values]
    def _col_x(item, idx):
        # 对齐 ET：x 的索引为 0 时省略 v 属性（OOXML 默认 0），否则 WPS
        # 对首个列字段/值字段列的映射判定不完整，导致后续列丢失表头样式。
        if idx == 0:
            ET.SubElement(item, f"{{{MAIN_NS}}}x")
        else:
            ET.SubElement(item, f"{{{MAIN_NS}}}x", {"v": str(idx)})
    if value_count > 1:
        # 多值：colItems 按值分块，块内按列字段层级展开，非最内层组后跟
        # 小计项（t=default，对齐参考文件）。x 数组顺序与 colFields 一致：
        # [值轴, 列字段...]；r=与上一项共享的前缀长度（共享前缀的 x 可省略）；
        # i=值字段序号（首块省略）。grand 项为纯 t=grand+空 x（无 i）。
        _prev_full = []
        def _push(attrs, xs_vals, force_shared=None):
            nonlocal _prev_full
            item = ET.SubElement(ci, f"{{{MAIN_NS}}}i", attrs)
            if force_shared is not None:
                shared = force_shared
            else:
                shared = 0
                while shared < len(xs_vals) and shared < len(_prev_full) and xs_vals[shared] == _prev_full[shared]:
                    shared += 1
            if shared > 0:
                item.set("r", str(shared))
            for xv in xs_vals[shared:]:
                _col_x(item, xv)
            _prev_full = xs_vals
        if col_width == 0:
            # 无列字段：colFields 仅值轴(-2)，colItems 每个值字段一项
            # （对齐 ET pivotTable1：<i><x/></i> / <i i="1"><x v="1"/></i>）。
            # 此时无列层级可分组，不能走 _emit（列键为空元组，取下标会越界）。
            ci_count = value_count
            for vi in range(value_count):
                attrs = {}
                if vi > 0:
                    attrs["i"] = str(vi)
                item = ET.SubElement(ci, f"{{{MAIN_NS}}}i", attrs)
                _col_x(item, vi)
        else:
            def _emit(level, members, vi, path):
                if level == col_width - 1:
                    for ck in members:
                        attrs = {}
                        if vi > 0:
                            attrs["i"] = str(vi)
                        _push(attrs, [vi] + [col_maps[fi].get(fv, 0) for fi, fv in zip(col_indices, ck)])
                    return
                groups = OrderedDict()
                for ck in members:
                    groups.setdefault(ck[level], []).append(ck)
                for gval, gcols in groups.items():
                    _emit(level + 1, gcols, vi, path + (gval,))
                    # 小计项：对齐参考（WPS 原生）——r=1 仅共享值轴，路径 x 显式写出
                    attrs = {"t": "default"}
                    if vi > 0:
                        attrs["i"] = str(vi)
                    _push(attrs, [vi] + [col_maps[col_indices[gj]].get(gv, 0) for gj, gv in enumerate(path + (gval,))], force_shared=1)
            ci_count = 0
            for vi in range(value_count):
                before = len(ci)
                _emit(0, result["cols"], vi, ())
                ci_count += len(ci) - before
        if column_grand:
            ci_count += value_count
        ci.set("count", str(ci_count))
    else:
        # 单值：保持原有按列组合展开（无值轴）。
        ci_count = len(result["cols"]) + (1 if column_grand else 0)
        ci.set("count", str(ci_count))
        for col_key in result["cols"]:
            item = ET.SubElement(ci, f"{{{MAIN_NS}}}i")
            for field_idx, field_value in zip(col_indices, col_key):
                _col_x(item, col_maps[field_idx].get(field_value, 0))
        if column_grand:
            grand = ET.SubElement(ci, f"{{{MAIN_NS}}}i", {"t": "grand"})
            for _ in col_indices:
                ET.SubElement(grand, f"{{{MAIN_NS}}}x")
    if column_grand and value_count > 1:
        for _vi in range(value_count):
            grand = ET.SubElement(ci, f"{{{MAIN_NS}}}i", {"t": "grand"})
            ET.SubElement(grand, f"{{{MAIN_NS}}}x")
    dfs = ET.SubElement(root, f"{{{MAIN_NS}}}dataFields", {"count": str(value_count)})
    sort_index = None
    if sort_by is not None and sort_by in captions:
        sort_index = captions.index(sort_by)
    for i, (value_idx, agg) in enumerate(zip(value_indices, aggregations)):
        caption = (value_captions[i] if value_captions else None) or f"{_AGG_CAPTION[agg]}:{value_fields[i]}"
        data_attrs = {"name": caption, "fld": str(value_idx), "subtotal": _AGG_XML[agg]}
        if value_number_formats:
            data_attrs["numFmtId"] = str(_NUMFMT_IDS.get(value_number_formats[i], 0))
        elif number_format:
            data_attrs["numFmtId"] = str(_NUMFMT_IDS.get(number_format, 0))
        new_field = ET.SubElement(dfs, f"{{{MAIN_NS}}}dataField", data_attrs)
        if sort_index == i:
            # autoSortScope keeps the manual order after a refresh.
            # NOTE: the sortType attribute is intentionally NOT written —
            # openpyxl's DataField parser rejects unknown attributes, which
            # would make the whole file unloadable by openpyxl (and break this
            # module's own update/sync/delete which reopen files via openpyxl).
            # The static rowItems order above already guarantees the layout on
            # open; the scope element is a best-effort hint for refresh.
            scope = ET.SubElement(new_field, f"{{{MAIN_NS}}}autoSortScope")
            pivot_area = ET.SubElement(scope, f"{{{MAIN_NS}}}pivotArea")
            refs = ET.SubElement(pivot_area, f"{{{MAIN_NS}}}references", {"count": "1"})
            ref = ET.SubElement(refs, f"{{{MAIN_NS}}}reference", {"field": "4294967294", "count": "1", "selected": "0"})
            ET.SubElement(ref, f"{{{MAIN_NS}}}x", {"v": str(i)})
    ET.SubElement(root, f"{{{MAIN_NS}}}pivotTableStyleInfo", {"name": table_style, "showRowHeaders": "1", "showColHeaders": "1", "showLastColumn": "1"})
    return root


def _cache_rels(cache_num):
    return f'<?xml version="1.0" encoding="utf-8"?><Relationships xmlns="{PKG_REL_NS}"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/pivotCacheRecords" Target="pivotCacheRecords{cache_num}.xml"/></Relationships>'.encode()


def _table_rels(cache_num):
    return f'<?xml version="1.0" encoding="utf-8"?><Relationships xmlns="{PKG_REL_NS}"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/pivotCacheDefinition" Target="../pivotCache/pivotCacheDefinition{cache_num}.xml"/></Relationships>'.encode()


def _xml_value(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _col_letter(number):
    from openpyxl.utils import get_column_letter
    return get_column_letter(number)


def _col_index(letter):
    from openpyxl.utils import column_index_from_string
    return column_index_from_string(letter)


def _resolve_part(source_part: str, target: str) -> str:
    """Resolve an OOXML relationship target to a package part path."""
    if not target:
        return ""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(source_part), target))


def _pivot_source(contents, table_path):
    """Return source sheet/range recorded by the pivot cache."""
    rel_path = posixpath.dirname(table_path) + "/_rels/" + posixpath.basename(table_path) + ".rels"
    if rel_path not in contents:
        raise PivotError("pivot table relationship part is missing")
    rels = ET.fromstring(contents[rel_path])
    cache_rel = next((r for r in rels if r.get("Type", "").endswith("/pivotCacheDefinition")), None)
    if cache_rel is None:
        raise PivotError("pivot cache definition relationship is missing")
    cache_path = _resolve_part(table_path, cache_rel.get("Target", ""))
    cache = ET.fromstring(contents[cache_path])
    source = cache.find("m:cacheSource/m:worksheetSource", NS)
    if source is None or not source.get("sheet") or not source.get("ref"):
        raise PivotError("pivot cache source is not a worksheet range")
    return source.get("sheet"), source.get("ref")


def _cache_parts(contents, table_path):
    rel_path = posixpath.dirname(table_path) + "/_rels/" + posixpath.basename(table_path) + ".rels"
    if rel_path not in contents:
        raise PivotError("pivot table relationship part is missing")
    rels = ET.fromstring(contents[rel_path])
    cache_rel = next((r for r in rels if r.get("Type", "").endswith("/pivotCacheDefinition")), None)
    if cache_rel is None:
        raise PivotError("pivot cache definition relationship is missing")
    cache_path = _resolve_part(table_path, cache_rel.get("Target", ""))
    cache_rel_path = posixpath.dirname(cache_path) + "/_rels/" + posixpath.basename(cache_path) + ".rels"
    records_path = None
    if cache_rel_path not in contents:
        raise PivotError("pivot cache relationship part is missing")
    cache_rels = ET.fromstring(contents[cache_rel_path])
    records_rel = next((r for r in cache_rels if r.get("Type", "").endswith("/pivotCacheRecords")), None)
    if records_rel is None:
        raise PivotError("pivot cache records relationship is missing")
    records_path = _resolve_part(cache_path, records_rel.get("Target", ""))
    if cache_path not in contents or records_path not in contents:
        raise PivotError("pivot cache part is missing")
    return cache_path, cache_rel_path, records_path


def _cache_is_shared(contents, cache_path, current_table_path):
    users = 0
    for name, data in contents.items():
        if not name.startswith("xl/pivotTables/_rels/") or not name.endswith(".xml.rels"):
            continue
        table_path = name.replace("/_rels/", "/").removesuffix(".rels")
        root = ET.fromstring(data)
        if any(r.get("Type", "").endswith("/pivotCacheDefinition") and _resolve_part(table_path, r.get("Target", "")) == cache_path for r in root):
            users += 1
    return users > 1


def _read_source_rows(path: Path, source_sheet: str, source_range: str):
    # 源数据按 OOXML 缓存值解析（公式列取 <v> 计算值，不依赖 openpyxl data_only），
    # 与 _build_cache_definition / _sync_cache_to_source 保持同一精度口径。
    with zipfile.ZipFile(path) as zin:
        contents = {n: zin.read(n) for n in zin.namelist()}
    headers, rows = _parse_sheet_range(contents, source_sheet, source_range)
    if not headers or any(h is None for h in headers):
        raise PivotError("source range must have a non-empty header row")
    return [str(h) for h in headers], rows


def _describe_header_changes(old_headers, new_headers):
    if len(old_headers) != len(new_headers):
        return [f"column_count {len(old_headers)}->{len(new_headers)}"]
    changes = []
    for idx, (old, new) in enumerate(zip(old_headers, new_headers), 1):
        if old != new:
            changes.append(f"column_{idx} {old!r}->{new!r}")
    if not changes and set(old_headers) != set(new_headers):
        changes.append("column_order_changed")
    return changes or ["header_schema_changed"]


def _wire_relationships(contents, pivot_sheet, cache_path, cache_num, table_path):
    wb = ET.fromstring(contents["xl/workbook.xml"])
    rels = ET.fromstring(contents["xl/_rels/workbook.xml.rels"])
    rid = _next_rid(rels)
    ET.SubElement(rels, f"{{{PKG_REL_NS}}}Relationship", {
        "Id": rid,
        "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/pivotCacheDefinition",
        "Target": cache_path.removeprefix("xl/"),
    })
    caches = wb.find("m:pivotCaches", NS)
    if caches is None:
        caches = ET.SubElement(wb, f"{{{MAIN_NS}}}pivotCaches")
    ET.SubElement(caches, f"{{{MAIN_NS}}}pivotCache", {"cacheId": str(cache_num - 1), f"{{{REL_NS}}}id": rid})

    sheet_path = _sheet_path(contents, pivot_sheet)
    rel_path = sheet_path.rsplit("/", 1)[0] + "/_rels/" + sheet_path.rsplit("/", 1)[1] + ".rels"
    rels_root = ET.fromstring(contents.get(rel_path, f'<Relationships xmlns="{PKG_REL_NS}"/>'.encode()))
    srid = _next_rid(rels_root)
    ET.SubElement(rels_root, f"{{{PKG_REL_NS}}}Relationship", {
        "Id": srid,
        "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/pivotTable",
        "Target": "../" + table_path.removeprefix("xl/"),
    })
    contents[rel_path] = ET.tostring(rels_root, encoding="utf-8", xml_declaration=True)
    contents["xl/workbook.xml"] = ET.tostring(wb, encoding="utf-8", xml_declaration=True)
    contents["xl/_rels/workbook.xml.rels"] = ET.tostring(rels, encoding="utf-8", xml_declaration=True)
    return contents


def _wire_content_types(contents, cache_num=1, table_num=1):
    root = ET.fromstring(contents["[Content_Types].xml"])
    existing = {node.get("PartName") for node in root.findall("ct:Override", NS)}
    entries = {
        f"/xl/pivotCache/pivotCacheDefinition{cache_num}.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.pivotCacheDefinition+xml",
        f"/xl/pivotCache/pivotCacheRecords{cache_num}.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.pivotCacheRecords+xml",
        f"/xl/pivotTables/pivotTable{table_num}.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.pivotTable+xml",
    }
    for part, content_type in entries.items():
        if part not in existing:
            ET.SubElement(root, f"{{{CT_NS}}}Override", {"PartName": part, "ContentType": content_type})
    contents["[Content_Types].xml"] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return contents


def _next_rid(root):
    ids = []
    for node in root:
        match = re.fullmatch(r"rId(\d+)", node.get("Id", ""))
        if match:
            ids.append(int(match.group(1)))
    return f"rId{max(ids, default=0) + 1}"


def _next_part_number(contents, prefix):
    nums = []
    pattern = re.compile(re.escape(prefix) + r"(\d+)\.xml$")
    for name in contents:
        m = pattern.match(name)
        if m:
            nums.append(int(m.group(1)))
    return max(nums, default=0) + 1


def _sheet_path(contents, sheet_name):
    wb = ET.fromstring(contents["xl/workbook.xml"])
    rels = ET.fromstring(contents["xl/_rels/workbook.xml.rels"])
    target_by_id = {r.get("Id"): r.get("Target") for r in rels}
    for sheet in wb.find("m:sheets", NS):
        if sheet.get("name") == sheet_name:
            target = target_by_id[sheet.get(f"{{{REL_NS}}}id")]
            target = target.lstrip("/")
            return target if target.startswith("xl/") else "xl/" + target
    raise PivotError(f"pivot sheet not found: {sheet_name}")


_FONT_CHILD_ORDER = [
    "b", "i", "strike", "outline", "shadow", "condense", "extend",
    "sz", "u", "vertAlign", "color", "name", "family", "charset", "scheme",
]

def _normalize_ooxml(contents):
    """Repair OOXML-schema violations that openpyxl (or hand-written XML)
    commonly introduce, so Excel opens the workbook without a repair prompt.

      1. drop the undeclared ``r:id`` on each ``pivotTableDefinition`` root
         (the relationship is already expressed by the ``.rels`` part);
      2. reorder each ``<font>`` child into the schema order (name near the
         end, matching what Excel itself writes);
      3. add the missing ``refreshedDate="0"`` on ``pivotCacheDefinition``;
      4. rewrite absolute ``Target="/xl/..."`` in every ``.rels`` part into a
         package-relative path (openpyxl emits absolute targets that Excel
         cannot resolve for pivot-cache relationships).

    Mutates the ``{part: bytes}`` map in place, right before it is zipped.
    """
    if "xl/styles.xml" in contents:
        contents["xl/styles.xml"] = _reorder_fonts(contents["xl/styles.xml"])
    for name in list(contents):
        if name.startswith("xl/pivotTables/") and name.endswith(".xml"):
            contents[name] = _drop_pivot_rid(contents[name])
        elif name.startswith("xl/pivotCache/pivotCacheDefinition") and name.endswith(".xml"):
            contents[name] = _ensure_cache_refreshed_date(contents[name])
        elif name.endswith(".rels"):
            contents[name] = _rel_relative(contents[name], name)

def _reorder_fonts(data):
    try:
        root = _LE.fromstring(data)
    except Exception:
        return data
    fonts = root.find(f"{{{MAIN_NS}}}fonts")
    if fonts is None:
        return data
    order = {n: i for i, n in enumerate(_FONT_CHILD_ORDER)}
    changed = False
    for font in list(fonts):
        children = list(font)
        if not children:
            continue
        ordered = sorted(
            children,
            key=lambda c: order.get(_LE.QName(c).localname, len(order)),
        )
        if [_LE.QName(c).localname for c in ordered] == [_LE.QName(c).localname for c in children]:
            continue
        for c in children:
            font.remove(c)
        for c in ordered:
            font.append(c)
        changed = True
    if not changed:
        return data
    return _LE.tostring(root, encoding="utf-8", xml_declaration=True)

# OOXML CT_pivotTableDefinition child order (as Excel writes it).
# pageFields must come AFTER colItems and BEFORE dataFields; a wrong order
# makes Excel report “XML 错误 行2列0” on the part.
_PIVOT_CHILD_ORDER = [
    "location", "pivotFields", "rowFields", "rowItems", "colFields",
    "colItems", "pageFields", "dataFields", "pivotTableStyleInfo",
    "extLst",
]


def _reorder_pivot_children(data):
    """Reorder ``pivotTableDefinition`` children into the schema order, so a
    ``pageFields`` accidentally placed before ``rowFields`` no longer makes
    Excel reject the part (row 2, col 0).
    """
    try:
        root = _LE.fromstring(data)
    except Exception:
        return data
    if _LE.QName(root).localname != "pivotTableDefinition":
        return data
    order = {n: i for i, n in enumerate(_PIVOT_CHILD_ORDER)}
    children = list(root)
    ordered = sorted(
        children, key=lambda c: order.get(_LE.QName(c).localname, len(order))
    )
    if [_LE.QName(c).localname for c in ordered] == [_LE.QName(c).localname for c in children]:
        return data
    for c in children:
        root.remove(c)
    for c in ordered:
        root.append(c)
    return _LE.tostring(root, encoding="utf-8", xml_declaration=True)


def _drop_pivot_rid(data):
    data = _reorder_pivot_children(data)
    try:
        root = _LE.fromstring(data)
    except Exception:
        return data
    if f"{{{REL_NS}}}id" not in root.attrib:
        return data
    del root.attrib[f"{{{REL_NS}}}id"]
    return _LE.tostring(root, encoding="utf-8", xml_declaration=True)



def _ensure_cache_refreshed_date(data):
    try:
        root = _LE.fromstring(data)
    except Exception:
        return data
    if _LE.QName(root).localname == "pivotCacheDefinition" and "refreshedDate" not in root.attrib:
        root.set("refreshedDate", "0")
        return _LE.tostring(root, encoding="utf-8", xml_declaration=True)
    return data

def _rel_relative(data, part_name):
    try:
        root = _LE.fromstring(data)
    except Exception:
        return data
    base = ""
    if "_rels" in part_name.split("/"):
        idx = part_name.split("/").index("_rels")
        if idx > 0:
            base = posixpath.join(*part_name.split("/")[:idx])
    changed = False
    for rel in root:
        t = rel.get("Target")
        if t and t.startswith("/"):
            rel.set("Target", posixpath.relpath(t.lstrip("/"), base))
            changed = True
    if not changed:
        return data
    return _LE.tostring(root, encoding="utf-8", xml_declaration=True)

def _serial_to_date(value):
    """Excel 日期序列号 -> datetime（OOXML 标准 1899-12-30 纪元）。"""
    try:
        serial = float(value)
    except (TypeError, ValueError):
        return None
    from datetime import timedelta
    return datetime(1899, 12, 30) + timedelta(days=serial)


def _cell_value(c, contents):
    """按存储类型还原单个单元格的值：数值->int/float，字符串->str。"""
    t = c.get("t")
    v_el = c.find(f"{{{MAIN_NS}}}v")
    if t == "s":
        idx = int(v_el.text) if v_el is not None and v_el.text else 0
        ss = contents.get("xl/sharedStrings.xml")
        if ss is None:
            return None
        sroot = ET.fromstring(ss)
        sis = sroot.findall(f"{{{MAIN_NS}}}si")
        if idx < len(sis):
            return "".join(tt.text or "" for tt in sis[idx].iter(f"{{{MAIN_NS}}}t"))
        return None
    if t == "inlineStr":
        is_el = c.find(f"{{{MAIN_NS}}}is")
        if is_el is None:
            return None
        return "".join(tt.text or "" for tt in is_el.iter(f"{{{MAIN_NS}}}t"))
    if t == "str":
        return v_el.text if v_el is not None else None
    if v_el is None or v_el.text is None:
        return None
    vt = v_el.text
    if re.fullmatch(r"-?\d+", vt):
        try:
            return int(vt)
        except ValueError:
            return vt
    try:
        return float(vt)
    except ValueError:
        return vt


def _parse_sheet_range(contents, sheet_name, ref):
    """从已解包内容解析源工作表指定 A1 区域，返回 (headers, rows)。"""
    sheet_path = _sheet_path(contents, sheet_name)
    root = ET.fromstring(contents[sheet_path])
    cells = {}
    for c in root.iter(f"{{{MAIN_NS}}}c"):
        r = c.get("r")
        if not r:
            continue
        mt = re.match(r"^([A-Z]+)(\d+)$", r)
        if not mt:
            continue
        cells[(mt.group(1), int(mt.group(2)))] = c
    min_col, min_row, max_col, max_row = _parse_a1_range(ref)
    headers, rows = [], []
    for row in range(min_row, max_row + 1):
        line = []
        for col_i in range(min_col, max_col + 1):
            c = cells.get((_col_letter(col_i), row))
            line.append(_cell_value(c, contents) if c is not None else None)
        if row == min_row:
            headers = line
        else:
            rows.append(line)
    return headers, rows


def _column_raw_strings(contents, sheet_name, ref):
    """返回源工作表 ref 区域内每列数值单元格的原始字符串（用于精度对齐）。"""
    sheet_path = _sheet_path(contents, sheet_name)
    root = ET.fromstring(contents[sheet_path])
    cells = {}
    for c in root.iter(f"{{{MAIN_NS}}}c"):
        r = c.get("r")
        if not r:
            continue
        mt = re.match(r"^([A-Z]+)(\d+)$", r)
        if not mt:
            continue
        cells[(mt.group(1), int(mt.group(2)))] = c
    min_col, min_row, max_col, max_row = _parse_a1_range(ref)
    cols = [[] for _ in range(min_col, max_col + 1)]
    for row in range(min_row + 1, max_row + 1):
        for col_i in range(min_col, max_col + 1):
            c = cells.get((_col_letter(col_i), row))
            if c is None:
                continue
            v_el = c.find(f"{{{MAIN_NS}}}v")
            t = c.get("t")
            if t in (None, "n") and v_el is not None and v_el.text is not None:
                cols[col_i - min_col].append(v_el.text)
    return cols


def _sync_cache_to_source(contents):
    """Rebuild every pivot cache so its sharedItems/records match the CURRENT
    source-sheet values value-for-value (parsed from the package contents, no
    openpyxl round-trip needed).

    openpyxl's ``load_workbook().save()`` truncates source-sheet floats from
    full precision (e.g. 0.39478957915831703) to the shortest Python ``float``
    representation (0.394789579158317), so the pre-existing cached
    sharedItems/records contain a value that no longer exists in the source,
    and Excel reports "已修复的记录: pivotCacheDefinition*" on open.

    Parse the live source range from the OOXML parts and rebuild each cache's
    sharedItems and records from those exact cell values (date columns are
    re-derived from the field's original ``d`` type), keeping the cache
    consistent with the source again.
    """
    for name in list(contents):
        if not (name.startswith("xl/pivotCache/pivotCacheDefinition") and name.endswith(".xml")):
            continue
        try:
            root = ET.fromstring(contents[name])
        except ET.ParseError:
            continue
        src = root.find(f"{{{MAIN_NS}}}cacheSource/{{{MAIN_NS}}}worksheetSource")
        if src is None:
            continue
        sheet, ref = src.get("sheet"), src.get("ref")
        if not sheet or not ref:
            continue
        orig_types = []
        cfs = root.find(f"{{{MAIN_NS}}}cacheFields")
        if cfs is not None:
            for cf in cfs.findall(f"{{{MAIN_NS}}}cacheField"):
                si = cf.find(f"{{{MAIN_NS}}}sharedItems")
                tag = None
                if si is not None and len(si):
                    tag = si[0].tag.split("}")[-1]
                orig_types.append(tag)
        try:
            headers, rows = _parse_sheet_range(contents, sheet, ref)
        except Exception:
            continue
        if not headers or not rows:
            continue
        width = len(headers)
        for i in range(width):
            if i < len(orig_types) and orig_types[i] == "d":
                for row in rows:
                    if i < len(row):
                        d = _serial_to_date(row[i])
                        if d is not None:
                            row[i] = d
        new_root = _build_cache_definition(sheet, ref, headers, rows)
        # 数值精度对齐：把 sharedItems 的数值 v 换成源数据原始字符串，消除
        # openpyxl 污染导致的位数截断（如 0.667193259610321 -> 0.6671932596103211），
        # 否则 Excel 用字符串精度校验会报"已修复的记录: pivotCacheDefinition*"。
        try:
            raw_cols = _column_raw_strings(contents, sheet, ref)
            fields_el = new_root.find(f"{{{MAIN_NS}}}cacheFields")
            if fields_el is not None:
                for i, field_el in enumerate(fields_el.findall(f"{{{MAIN_NS}}}cacheField")):
                    si = field_el.find(f"{{{MAIN_NS}}}sharedItems")
                    if si is None or not len(si) or not si[0].tag.endswith("}n"):
                        continue
                    if i < len(raw_cols):
                        mapping = {}
                        for rs in raw_cols[i]:
                            try:
                                mapping.setdefault(float(rs), rs)
                            except (TypeError, ValueError):
                                pass
                        for child in si:
                            v = child.get("v")
                            if v is not None:
                                try:
                                    child.set("v", mapping.get(float(v), v))
                                except ValueError:
                                    pass
        except Exception:
            pass
        for k, v in root.attrib.items():
            if k not in new_root.attrib:
                new_root.set(k, v)
        contents[name] = ET.tostring(new_root, encoding="utf-8", xml_declaration=True)
        rec_name = name.replace("pivotCacheDefinition", "pivotCacheRecords")
        if rec_name in contents:
            contents[rec_name] = ET.tostring(
                _build_cache_records(headers, rows),
                encoding="utf-8", xml_declaration=True,
            )


def _normalize_ooxml_file(path):
    """Read an existing ``.xlsx``, apply the OOXML-schema repairs that
    ``_normalize_ooxml`` performs, and write the result back atomically.

    This is the hook for flows that re-serialize the workbook through
    ``openpyxl`` (e.g. adding a chart with ``load_workbook().save()``), where
    the pivot parts get rewritten with schema violations that the in-memory
    ``_normalize_ooxml`` (attached to ``_atomic_zip_write``) would otherwise
    miss.  Call this right after any openpyxl ``save()`` on a file that
    contains pivot tables.
    """
    path = Path(path)
    with zipfile.ZipFile(path, "r") as zin:
        contents = {name: zin.read(name) for name in zin.namelist()}
    _normalize_ooxml(contents)
    _sync_cache_to_source(contents)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in contents.items():
            zout.writestr(name, data)
    try:
        tmp.replace(path)
    except PermissionError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise PivotError(
            f"无法写入文件 {path}：文件可能正被 WPS/Excel 打开或占用，请关闭后重试"
        ) from exc


def _atomic_zip_write(path, contents):
    _normalize_ooxml(contents)
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in contents.items():
            zout.writestr(name, data)
    try:
        tmp.replace(path)
    except PermissionError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise PivotError(
            f"无法写入文件 {path}：文件可能正被 WPS/Excel 打开或占用，请关闭后重试"
        ) from exc
