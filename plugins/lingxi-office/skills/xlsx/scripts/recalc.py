"""
Excel Formula Recalculation Script
Recalculates all formulas in an Excel file using the pure-Python `formulas` library.
Falls back to static analysis when the formulas library cannot handle certain functions.
"""

import argparse
import json
import math
import os
import re
import signal
import sys
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.worksheet.datavalidation import DataValidation as _DV
from openpyxl.worksheet.formula import ArrayFormula as _ArrayFormula

try:
    from .dynamic_array import (
        _balanced,
        encode_dynamic_arrays,
        dynamic_formula_locations,
        materialize_dynamic_arrays,
    )
    from .formula_dependencies import circular_formula_cells, unverified_formula_dependents
    from .recalc_files import new_recalc_temp_file
    from .formula_optimization import optimize_formulas, supported_functions
except ImportError:  # 兼容 `python recalc.py` 的脚本入口。
    from dynamic_array import (_balanced, encode_dynamic_arrays, dynamic_formula_locations,
                               materialize_dynamic_arrays)
    from formula_dependencies import circular_formula_cells, unverified_formula_dependents
    from recalc_files import new_recalc_temp_file
    from formula_optimization import optimize_formulas, supported_functions

# WPS/Kdocs exports add a non-standard 'id' attribute to <dataValidation> nodes.
# openpyxl strictly rejects unknown kwargs, so we patch to tolerate them.
_dv_orig_init = _DV.__init__

def _dv_patched_init(self, *args, **kwargs):
    kwargs.pop('id', None)
    _dv_orig_init(self, *args, **kwargs)

_DV.__init__ = _dv_patched_init

EXCEL_ERRORS = [
    '#VALUE!', '#DIV/0!', '#REF!', '#NAME?', '#NULL!', '#NUM!', '#N/A',
    '#CALC!', '#SPILL!',
]


def _exact_error_code(value: object) -> str | None:
    """Return an Excel error only when the complete value is that error."""
    normalized = str(value).strip().upper()
    return next((error for error in EXCEL_ERRORS if normalized == error), None)

# Aggregate functions that receive IF(range, range) as a scalar in Excel (non-array mode)
# but as an element-wise array in the Python formulas engine — recalc passes, Excel shows #VALUE!.
_ARRAY_FORMULA_AGGREGATES = (
    'MEDIAN', 'AVERAGE', 'SUM', 'MAX', 'MIN', 'COUNT', 'STDEV', 'STDEVP',
    'VAR', 'VARP', 'PRODUCT', 'LARGE', 'SMALL',
)
_AGGREGATE_WITH_IF_RE = re.compile(
    rf'\b(?:{"|".join(_ARRAY_FORMULA_AGGREGATES)})\s*\(\s*@?\s*IF\s*\(',
    re.IGNORECASE,
)
_IF_CALL_RE = re.compile(r'\bIF\s*\(', re.IGNORECASE)

# WPS-proprietary pseudo-formulas that are not real calculations (e.g. embedded images).
_WPS_PSEUDO_FORMULAS = ('=DISPIMG(', '=_XLFN.DISPIMG(')


def _decode_process_output(data) -> str:
    """Decode subprocess pipe output robustly across UTF-8/GBK environments."""
    if data is None:
        return ''
    if isinstance(data, str):
        return data
    for enc in ('utf-8', 'gb18030'):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode('utf-8', errors='replace')


def _cell_formula_info(cell) -> tuple[str, bool] | None:
    """Return (formula_text, is_array_formula) or None if the cell has no formula."""
    value = cell.value
    if isinstance(value, _ArrayFormula):
        text = value.text or ''
        if text.startswith('='):
            return text, True
        return None
    if value and isinstance(value, str) and value.startswith('='):
        return value, False
    return None


def _count_formulas(filename: str) -> tuple[int, list[tuple[str, str, str, bool]]]:
    """Return (count, [(sheet, coordinate, formula_text, is_array_formula), ...])."""
    wb = load_workbook(filename, data_only=False)
    cells = []
    for sheet_name in wb.sheetnames:
        for row in wb[sheet_name].iter_rows():
            for cell in row:
                info = _cell_formula_info(cell)
                if info is None:
                    continue
                formula, is_array = info
                upper = formula.upper()
                if any(upper.startswith(p) for p in _WPS_PSEUDO_FORMULAS):
                    continue
                cells.append((sheet_name, cell.coordinate, formula, is_array))
    wb.close()
    return len(cells), cells


def _parse_solution_key(key: str) -> str | None:
    """Extract 'Sheet!Cell' location from a formulas solution key.

    Keys look like: "'[file.xlsx]Sheet1'!B2" or "'[file.xlsx]Sheet1'!A1:A3"
    Returns "Sheet1!B2" or None if the key is a range (not a single cell).
    """
    m = re.search(r"\](.+?)'!([A-Z]+\d+)$", key)
    if m:
        return f'{m.group(1)}!{m.group(2)}'
    return None


def _register_namespaces(xml_bytes: bytes) -> None:
    """Register all XML namespace prefixes found in the document."""
    for event, data in ET.iterparse(BytesIO(xml_bytes), events=['start-ns']):
        prefix, uri = data
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass


def _inject_cached_values(filepath: str, cache_map: dict[tuple[str, str], object]) -> None:
    """Write calculated values into xlsx formula cells as cached values.

    Modifies the xlsx file in-place by adding <v> elements alongside <f> elements
    in the sheet XML, so programs reading with data_only=True see the values.
    """
    if not cache_map:
        return

    NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    RELS_NS = 'http://schemas.openxmlformats.org/package/2006/relationships'
    RELS_OFFICEREL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'

    with zipfile.ZipFile(filepath, 'r') as zin:
        file_list = zin.namelist()
        contents = {name: zin.read(name) for name in file_list}

    wb_path = 'xl/workbook.xml'
    rels_path = 'xl/_rels/workbook.xml.rels'
    if wb_path not in contents or rels_path not in contents:
        return

    _register_namespaces(contents[wb_path])
    wb_root = ET.fromstring(contents[wb_path])
    sheets_el = wb_root.find(f'{{{NS}}}sheets')
    if sheets_el is None:
        return
    sheet_rid = {}
    for s in sheets_el.findall(f'{{{NS}}}sheet'):
        name = s.get('name')
        rid = s.get(f'{{{RELS_NS}}}id') or s.get(f'{{{RELS_OFFICEREL}}}id')
        if name and rid:
            sheet_rid[name] = rid

    _register_namespaces(contents[rels_path])
    rels_root = ET.fromstring(contents[rels_path])
    rid_file = {}
    for rel in rels_root:
        rid = rel.get('Id')
        target = rel.get('Target')
        if rid and target:
            rid_file[rid] = f'xl/{target}' if not target.startswith('/') else target.lstrip('/')

    by_sheet: dict[str, dict[str, object]] = {}
    for (sheet_name, cell_ref), value in cache_map.items():
        by_sheet.setdefault(sheet_name, {})[cell_ref] = value

    name_upper_to_actual = {name.upper(): name for name in sheet_rid}

    modified_any = False
    for sheet_name, cell_values in by_sheet.items():
        actual_name = name_upper_to_actual.get(sheet_name.upper())
        if not actual_name:
            continue
        rid = sheet_rid[actual_name]
        xml_path = rid_file.get(rid)
        if not xml_path or xml_path not in contents:
            continue

        raw = contents[xml_path]
        _register_namespaces(raw)
        root = ET.fromstring(raw)
        sheet_data = root.find(f'{{{NS}}}sheetData')
        if sheet_data is None:
            continue

        modified = False
        for row_el in sheet_data.findall(f'{{{NS}}}row'):
            for cell_el in row_el.findall(f'{{{NS}}}c'):
                ref = cell_el.get('r')
                if ref not in cell_values:
                    continue
                f_el = cell_el.find(f'{{{NS}}}f')
                if f_el is None:
                    continue

                value = cell_values[ref]
                v_el = cell_el.find(f'{{{NS}}}v')
                if v_el is None:
                    v_el = ET.SubElement(cell_el, f'{{{NS}}}v')

                error_code = _exact_error_code(value)
                if error_code is not None:
                    cell_el.set('t', 'e')
                    v_el.text = error_code
                elif isinstance(value, bool):
                    cell_el.set('t', 'b')
                    v_el.text = '1' if value else '0'
                elif isinstance(value, (int, float)):
                    if 't' in cell_el.attrib:
                        del cell_el.attrib['t']
                    v_el.text = str(float(value))
                elif isinstance(value, str):
                    cell_el.set('t', 'str')
                    v_el.text = value
                else:
                    v_el.text = str(value)

                modified = True

        if modified:
            buf = BytesIO()
            ET.ElementTree(root).write(buf, xml_declaration=True, encoding='UTF-8')
            contents[xml_path] = buf.getvalue()
            modified_any = True

    if modified_any:
        out = BytesIO()
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zout:
            for name in file_list:
                zout.writestr(name, contents[name])
        tmp_path = new_recalc_temp_file(filepath, prefix='cache-', suffix='.xlsx')
        with tmp_path.open('wb') as f:
            f.write(out.getvalue())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, filepath)


def _dynamic_formula_locations(filename: str) -> set[tuple[str, str]]:
    return dynamic_formula_locations(filename)


def _make_formula_engine_input(
    filepath: str,
    ignored_formula_locations: set[tuple[str, str]],
    *, optimize: bool = False, optimization_report: list | None = None,
) -> str | None:
    """Create a calculation view with isolated formulas replaced by values.

    The formulas package cannot parse some newer functions such as LET with
    SEQUENCE.  Dynamic-array results have already been cached by the skill,
    so removing their formula nodes lets independent ordinary formulas run.
    Blocked ordinary formulas are also removed here and excluded from writeback.
    """
    if not ignored_formula_locations and not optimize:
        return None
    NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    RELS_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    PKG_RELS_NS = 'http://schemas.openxmlformats.org/package/2006/relationships'
    with zipfile.ZipFile(filepath, 'r') as archive:
        contents = {name: archive.read(name) for name in archive.namelist()}
    if 'xl/workbook.xml' not in contents or 'xl/_rels/workbook.xml.rels' not in contents:
        return None
    workbook_root = ET.fromstring(contents['xl/workbook.xml'])
    rels_root = ET.fromstring(contents['xl/_rels/workbook.xml.rels'])
    relationships = {
        item.get('Id'): item.get('Target', '')
        for item in rels_root
        if item.get('Id')
    }
    sheet_paths = {}
    sheets = workbook_root.find(f'{{{NS}}}sheets')
    if sheets is not None:
        for sheet in sheets:
            rid = sheet.get(f'{{{RELS_NS}}}id')
            target = relationships.get(rid, '')
            if target:
                sheet_paths[sheet.get('name')] = (
                    target.lstrip('/') if target.startswith('/') else f'xl/{target}'
                )
    modified = set()
    by_sheet = {}
    for sheet, coordinate in ignored_formula_locations:
        by_sheet.setdefault(sheet, set()).add(coordinate.upper())
    for sheet, coordinates in by_sheet.items():
        xml_path = sheet_paths.get(sheet)
        if not xml_path or xml_path not in contents:
            continue
        root = ET.fromstring(contents[xml_path])
        for cell in root.iter(f'{{{NS}}}c'):
            if cell.get('r', '').upper() not in coordinates:
                continue
            formula = cell.find(f'{{{NS}}}f')
            if formula is not None:
                cell.remove(formula)
                cell.attrib.pop('cm', None)
                modified.add(xml_path)
        if xml_path in modified:
            contents[xml_path] = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    if optimize:
        optimized = optimize_formulas(contents, sheet_paths)
        if optimization_report is not None:
            optimization_report.extend(optimized)
        if optimized:
            modified.add('optimization')
    if not modified:
        return None
    temporary_path = new_recalc_temp_file(filepath, prefix='xlsx-engine-', suffix='.xlsx')
    with zipfile.ZipFile(temporary_path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in contents.items():
            archive.writestr(name, data)
    return str(temporary_path)


def _calculate_and_check(
    abs_path: str,
    ignored_formula_locations: set[tuple[str, str]] | None = None,
    mark_phase=None,
    optimize: bool = False,
    optimization_report: list | None = None,
) -> tuple[str | None, int, dict]:
    """Calculate formulas, inject cached values, and detect errors.

    Returns (calc_error_msg_or_None, total_errors, error_summary).
    If calc_error_msg is not None, the calculation failed entirely.
    """
    try:
        import formulas
    except ImportError:
        return 'formulas library not installed (pip install formulas)', 0, {}

    # Build set of cells containing WPS pseudo-formulas (e.g. DISPIMG) to skip.
    pseudo_cells: set[str] = set()
    try:
        wb_tmp = load_workbook(abs_path, data_only=False)
        for sn in wb_tmp.sheetnames:
            for row in wb_tmp[sn].iter_rows():
                for c in row:
                    if c.value and isinstance(c.value, str):
                        upper = c.value.upper()
                        if any(upper.startswith(p) for p in _WPS_PSEUDO_FORMULAS):
                            pseudo_cells.add(f'{sn}!{c.coordinate}')
        wb_tmp.close()
    except Exception:
        pass

    if mark_phase is not None:
        mark_phase("ordinary_prepare")
    engine_path = _make_formula_engine_input(
        abs_path, ignored_formula_locations or set(), optimize=optimize,
        optimization_report=optimization_report,
    )
    try:
        os.environ['TQDM_DISABLE'] = '1'
        if mark_phase is not None:
            mark_phase("ordinary_model_build")
        xl_model = formulas.ExcelModel().loads(engine_path or abs_path).finish()
        if mark_phase is not None:
            mark_phase("ordinary_evaluate")
        solution = xl_model.calculate()
    except Exception as e:
        return str(e), 0, {}

    import numpy as np
    error_details: dict[str, list[str]] = {err: [] for err in EXCEL_ERRORS}
    total_errors = 0
    cache_map: dict[tuple[str, str], object] = {}
    ignored_formula_locations = {
        (sheet.upper(), cell.upper())
        for sheet, cell in (ignored_formula_locations or set())
    }

    for key, ranges_obj in solution.items():
        location = _parse_solution_key(key)
        if location is None:
            continue
        if location in pseudo_cells:
            continue

        sheet_name, cell_ref = location.split('!', 1)
        location_key = (sheet_name.upper(), cell_ref.upper())
        if location_key in ignored_formula_locations:
            continue

        try:
            values = np.asarray(ranges_obj.value).flat
        except Exception:
            continue

        for val in values:
            val_str = str(val)
            is_error = False
            error_code = _exact_error_code(val_str)
            if error_code is not None:
                error_details[error_code].append(location)
                total_errors += 1
                is_error = True
                cache_map[(sheet_name, cell_ref)] = val_str

            if not is_error and isinstance(val, float):
                if math.isinf(val):
                    error_details['#DIV/0!'].append(location)
                    total_errors += 1
                    cache_map[(sheet_name, cell_ref)] = '#DIV/0!'
                elif math.isnan(val):
                    error_details['#VALUE!'].append(location)
                    total_errors += 1
                    cache_map[(sheet_name, cell_ref)] = '#VALUE!'
                else:
                    cache_map[(sheet_name, cell_ref)] = val
            elif not is_error:
                try:
                    native = val.item() if hasattr(val, 'item') else val
                except Exception:
                    native = val
                if isinstance(native, (int, float, str, bool)):
                    cache_map[(sheet_name, cell_ref)] = native

    if mark_phase is not None:
        mark_phase("ordinary_cache_write")
    try:
        _inject_cached_values(abs_path, cache_map)
    except Exception as exc:
        return f'Failed to write ordinary formula caches: {exc}', 0, {}

    error_summary = {}
    for err_type, locations in error_details.items():
        if locations:
            error_summary[err_type] = {
                'count': len(locations),
                'locations': locations[:20],
            }
    return None, total_errors, error_summary


def _if_condition_has_range(formula: str) -> bool:
    """Return True when any IF()'s first argument contains a range reference (colon).

    Uses parenthesis balancing so nested calls like ``IF(SUM(A1:A5)>0, B1:B5)``
    are detected; a flat ``[^)]*`` regex stops at the first inner ``)``.
    """
    for match in _IF_CALL_RE.finditer(formula):
        start = match.end()
        depth = 1
        in_string = False
        string_char = ''
        i = start
        while i < len(formula) and depth > 0:
            ch = formula[i]
            if in_string:
                if ch == string_char:
                    in_string = False
            elif ch in ('"', "'"):
                in_string = True
                string_char = ch
            elif ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            elif ch == ',' and depth == 1:
                if ':' in formula[start:i]:
                    return True
                break
            i += 1
    return False


def _needs_array_formula_marker(formula: str) -> bool:
    """Return True when a formula works in Python recalc but fails in Excel without array mode.

    Example: ``=MEDIAN(IF(G13:G14<>"", G13:G14))``
    - Python ``formulas``: IF evaluates range element-wise → MEDIAN gets a list → correct value
    - Excel (normal formula): IF only evaluates the first cell → MEDIAN gets a scalar/error → #VALUE!
    """
    if not _AGGREGATE_WITH_IF_RE.search(formula):
        return False
    return _if_condition_has_range(formula)


def _detect_array_formula_risks(
    formula_cells: list[tuple[str, str, str, bool]],
) -> tuple[int, dict]:
    """Flag formulas that recalc validates but Excel renders as #VALUE! without array mode."""
    locations: list[str] = []
    for sheet_name, coord, formula, is_array in formula_cells:
        if is_array:
            continue
        if _needs_array_formula_marker(formula):
            locations.append(f'{sheet_name}!{coord}')

    if not locations:
        return 0, {}

    return len(locations), {
        'array_formula_risk': {
            'count': len(locations),
            'locations': locations[:20],
            'hint': (
                '这些公式在 recalc 中可算出正确值，但 Excel 非数组公式模式下会显示 #VALUE!。'
                '请改写为不需要数组公式的写法，例如 MEDIAN(range) 代替 MEDIAN(IF(range<>"", range))，'
                '或使用 AVERAGEIF / AGGREGATE 等原生支持区域的函数。'
            ),
        },
    }


def _static_analyze(formula_cells: list[tuple[str, str, str, bool]],
                    sheet_names: list[str]) -> tuple[int, dict]:
    """Lightweight structural checks when full calculation is unavailable.

    Checks:
    - Referenced sheet names exist in the workbook
    - Parentheses are balanced
    """
    error_details: dict[str, list[str]] = {}
    total_errors = 0

    # A quoted sheet name may contain punctuation and escaped apostrophes,
    # e.g. ``'Data-7'!`` or ``'O''Brien-7'!``.  Keep the unquoted fallback
    # for ordinary names while allowing Chinese names in the quoted branch.
    sheet_ref_re = re.compile(r"'((?:[^']|'')+)'!|([A-Za-z_]\w*)!")

    for sheet_name, coord, formula, _is_array in formula_cells:
        location = f'{sheet_name}!{coord}'

        if not _balanced(formula):
            error_details.setdefault('syntax_error', []).append(location)
            total_errors += 1
            continue

        for m in sheet_ref_re.finditer(formula):
            ref_sheet = (m.group(1) or m.group(2)).replace("''", "'")
            if ref_sheet not in sheet_names:
                error_details.setdefault('#REF!', []).append(location)
                total_errors += 1
                break

    error_summary = {}
    for err_type, locations in error_details.items():
        if locations:
            error_summary[err_type] = {
                'count': len(locations),
                'locations': locations[:20],
            }
    return total_errors, error_summary


def _summary_total(error_summary: dict) -> int:
    """Keep total_errors consistent with the aggregated error summary."""
    return sum(int(item.get('count', 0)) for item in error_summary.values())


def _record_calculation_failure(error_summary: dict, calc_error: str) -> None:
    """Prevent an engine dispatch failure from being reported as success."""
    if not calc_error or calc_error.startswith('formulas library not installed'):
        return
    error_summary['calculation_error'] = {
        'count': 1,
        'locations': [],
        'hint': (
            '公式引擎未完成整簿计算，已停止使用可能不完整的缓存；'
            f'引擎信息：{calc_error}'
        ),
    }


def _recalc_impl(filename: str, dynamic_array: str = 'encode', mark_phase=None,
                 optimize: bool = False) -> dict:
    """Core recalc logic executed inside the subprocess."""
    if not Path(filename).exists():
        return {'error': f'File {filename} does not exist'}

    abs_path = str(Path(filename).absolute())

    if mark_phase is not None:
        mark_phase("read_workbook")
    try:
        formula_count, formula_cells = _count_formulas(abs_path)
    except Exception as e:
        return {'error': f'Failed to read workbook: {e}'}

    if formula_count == 0:
        return {
            'status': 'success',
            'total_errors': 0,
            'total_formulas': 0,
            'error_summary': {},
            'dynamic_arrays': [],
            'dynamic_array_conflicts': [],
        }

    if mark_phase is not None:
        mark_phase('formula_syntax_check')
    invalid = [f'{sheet}!{cell}' for sheet, cell, formula, _array in formula_cells
               if not _balanced(formula)]
    if invalid:
        return {
            'status': 'errors_found', 'total_formulas': formula_count,
            'total_errors': len(invalid), 'formula_syntax_errors': invalid,
            'error_summary': {'formula_syntax_error': {
                'count': len(invalid), 'locations': invalid[:20],
                'hint': '公式括号或引号不匹配，已停止重算并保留原文件及已有缓存。',
            }},
        }
    if mark_phase is not None:
        mark_phase('circular_reference_check')
    workbook = load_workbook(abs_path, data_only=False)
    try:
        circular = circular_formula_cells(workbook, formula_cells)
    finally:
        workbook.close()
    if circular:
        return {
            'status': 'errors_found', 'total_formulas': formula_count,
            'total_errors': len(circular), 'circular_references': circular,
            'error_summary': {'circular_reference': {
                'count': len(circular), 'locations': circular[:20],
                'hint': '检测到循环引用，已停止重算并保留原文件及已有缓存。',
            }},
        }

    dynamic_summary = {}
    dynamic_result = {}
    dynamic_materialized = 0
    dynamic_encoded = 0
    dynamic_unsupported: list[str] = []
    dynamic_unsupported_details: list[dict] = []
    dynamic_arrays: list[dict] = []
    dynamic_array_conflicts: list[dict] = []
    dynamic_locations: set[tuple[str, str]] = set()
    if dynamic_array in {'materialize', 'encode'}:
        if mark_phase is not None:
            mark_phase("dynamic_arrays")
        try:
            if dynamic_array == 'encode':
                dynamic_result = encode_dynamic_arrays(abs_path)
                dynamic_encoded = dynamic_result['encoded']
            else:
                dynamic_result = materialize_dynamic_arrays(abs_path)
                dynamic_materialized = dynamic_result['materialized']
            dynamic_summary = dynamic_result['errors']
            dynamic_unsupported = dynamic_result.get('unsupported', [])
            dynamic_unsupported_details = dynamic_result.get('unsupported_details', [])
            dynamic_arrays = dynamic_result.get('dynamic_arrays', [])
            dynamic_array_conflicts = dynamic_result.get('dynamic_array_conflicts', [])
        except Exception as e:
            return {'error': f'Dynamic array processing failed: {e}'}

    try:
        dynamic_locations = _dynamic_formula_locations(abs_path)
    except Exception as e:
        return {'error': f'Failed to inspect dynamic array formulas: {e}'}

    try:
        _remaining_count, formula_cells = _count_formulas(abs_path)
    except Exception as e:
        return {'error': f'Failed to read workbook after dynamic array materialization: {e}'}

    verified_arrays = set(dynamic_result.get('encoded_locations', []))
    if dynamic_array == 'encode':
        verified_arrays.update(item['location'] for item in dynamic_array_conflicts)
    unverified_arrays = sorted(
        f'{sheet}!{anchor}' for sheet, anchor in dynamic_locations
        if f'{sheet}!{anchor}' not in verified_arrays
    )
    result = {
        'total_formulas': formula_count,
        'dynamic_arrays_materialized': dynamic_materialized,
        'dynamic_arrays_encoded': dynamic_encoded,
        'dynamic_arrays_preserved': max(len(dynamic_locations) - dynamic_encoded, 0),
        'dynamic_arrays_unsupported': dynamic_unsupported,
        'dynamic_arrays_unsupported_details': dynamic_unsupported_details,
        'dynamic_arrays_unverified': unverified_arrays,
        'dynamic_arrays_withheld': dynamic_result.get('withheld_details', []),
        'dynamic_arrays': dynamic_arrays,
        'dynamic_array_conflicts': dynamic_array_conflicts,
        'dynamic_arrays_repaired': dynamic_result.get('dynamic_arrays_repaired', []),
    }

    skipped = set()
    unresolved = set()
    if unverified_arrays:
        if mark_phase is not None:
            mark_phase("ordinary_dependencies")
        workbook = load_workbook(abs_path, data_only=False)
        try:
            skipped, unresolved = unverified_formula_dependents(
                workbook, formula_cells, unverified_arrays, dynamic_arrays,
                dynamic_unsupported_details,
            )
        finally:
            workbook.close()
        skipped -= dynamic_locations
        unresolved -= dynamic_locations
        result['warning'] = 'Some dynamic arrays remain unverified; only affected ordinary formulas were skipped'
    result['ordinary_formulas_skipped'] = sorted(f'{sheet}!{cell}' for sheet, cell in skipped)
    result['ordinary_formulas_dependency_unresolved'] = sorted(
        f'{sheet}!{cell}' for sheet, cell in unresolved
    )
    ignored = dynamic_locations | skipped
    error_summary = {}
    optimization_report = []
    if any((sheet, cell) not in ignored for sheet, cell, _formula, _array in formula_cells):
        calc_error, total_errors, error_summary = _calculate_and_check(
            abs_path, ignored_formula_locations=ignored, mark_phase=mark_phase,
            optimize=optimize, optimization_report=optimization_report,
        )
        if calc_error is not None:
            if mark_phase is not None:
                mark_phase("static_analysis")
            error_summary = _static_recalc_analysis(abs_path, formula_cells)
            _record_calculation_failure(error_summary, calc_error)
            result['warning'] = f'Full recalculation unavailable, static analysis only: {calc_error}'
            result['engine_failed'] = True
    if optimize:
        result['optimization'] = {
            'enabled': True, 'supported_functions': supported_functions(),
            'optimized_count': len(optimization_report),
            'formulas': optimization_report,
        }
    if not result.get('engine_failed'):
        static_summary = _static_recalc_analysis(
            abs_path, [cell for cell in formula_cells if (cell[0], cell[1]) in ignored],
        )
        for code, details in static_summary.items():
            existing = error_summary.setdefault(code, {'count': 0, 'locations': []})
            existing['count'] += details['count']
            existing['locations'] = (existing['locations'] + details['locations'])[:20]

    _, array_risk_summary = _detect_array_formula_risks(formula_cells)
    error_summary.update(array_risk_summary)
    for code, details in dynamic_summary.items():
        existing = error_summary.get(code)
        if existing is None:
            error_summary[code] = details
        else:
            existing['count'] += details['count']
            existing['locations'] = (existing['locations'] + details['locations'])[:20]
    total_errors = _summary_total(error_summary)
    return {
        **result,
        'status': 'success' if total_errors == 0 else 'errors_found',
        'total_errors': total_errors,
        'error_summary': error_summary,
    }


def _static_recalc_analysis(filename: str, formula_cells) -> dict:
    workbook = load_workbook(filename, data_only=False)
    try:
        _, error_summary = _static_analyze(formula_cells, workbook.sheetnames)
    finally:
        workbook.close()
    return error_summary


def recalc(
    filename: str,
    timeout: int = 30,
    dynamic_array: str = 'encode',
    optimize: bool = False,
) -> dict:
    """Recalculate all formulas and scan for errors.

    Runs the heavy calculation in a **separate Python process** via
    ``subprocess.Popen`` so that a hung ``formulas`` library can be killed
    after *timeout* seconds.  Falls back to static analysis on timeout.

    Args:
        filename: Absolute path to the xlsx file.
        timeout: Max seconds before the subprocess is killed.
        dynamic_array: ``encode`` computes supported dynamic arrays and writes
            ``_xlfn.`` + ``ArrayFormula``; ``materialize`` writes static spill
            values; ``preserve`` leaves formulas for the viewer to handle.
        optimize: Enable registered calculation-view optimizations (standalone
            whole-column SUMIF/SUMIFS/SUM/COUNT); workbook formulas are preserved.

    Returns:
        dict with keys: status, total_errors, total_formulas, error_summary.
        When dynamic-array processing is enabled, ``dynamic_arrays`` contains
        the calculated spill plans and ``dynamic_array_conflicts`` contains
        blockers found before writing.
        On failure: dict with 'error' key.
    """
    source = Path(filename).resolve()
    phase_file = None
    initial = None
    result = {}
    try:
        initial = _file_signature(source.stat())
        phase_file = new_recalc_temp_file(source, prefix='phase-', suffix='.txt')
        result = _run_recalc_worker(source, timeout, dynamic_array, phase_file,
                                    optimize=optimize)
        changed = _file_signature(source.stat()) != initial
        incomplete = (result.get('error') or result.get('warning')
                      or result.get('engine_failed') or result.get('timed_out'))
        result['writeback'] = 'unchanged'
        if changed:
            result['writeback'] = 'partial' if incomplete else 'complete'
    except OSError as exc:
        result['error'] = f'Recalculation could not access the workbook: {exc}'
        result['writeback'] = 'unchanged' if initial is None else 'unknown'
    if phase_file is not None:
        result['temporary_files_dir'] = str(phase_file.parent)
    return result


def _file_signature(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_ino, info.st_size, info.st_mtime_ns


def _run_recalc_worker(source: Path, timeout: int, dynamic_array: str, phase_file: Path,
                       optimize: bool = False) -> dict:
    script = os.path.abspath(__file__)
    stdout = ''
    proc = None
    try:
        popen_kwargs = {
            'stdout': subprocess.PIPE,
            'stderr': subprocess.PIPE,
            'text': False,
        }
        if os.name == 'posix':
            popen_kwargs['preexec_fn'] = os.setsid
        elif os.name == 'nt':
            # Create a dedicated process group so we can terminate the process tree.
            popen_kwargs['creationflags'] = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)

        command = [sys.executable, script, str(source), '--dynamic-array', dynamic_array]
        if optimize:
            command.append('--optimize')
        proc = subprocess.Popen(
            [*command, '--worker'],
            env={**os.environ, 'LINGXI_RECALC_PHASE_FILE': str(phase_file)},
            **popen_kwargs,
        )
        stdout_raw, stderr_raw = proc.communicate(timeout=timeout)
        stdout = _decode_process_output(stdout_raw)
        stderr = _decode_process_output(stderr_raw)

        if proc.returncode == 0 and (stdout or '').strip():
            return json.loads(stdout)
        diagnostic = (stderr or stdout).strip()
        if len(diagnostic) > 2000:
            diagnostic = diagnostic[:500] + '\n... [truncated] ...\n' + diagnostic[-1500:]
        return {'error': f'Subprocess failed (rc={proc.returncode}): {diagnostic}'}
    except subprocess.TimeoutExpired:
        _stop_recalc_worker(proc)

        try:
            formula_count, formula_cells = _count_formulas(str(source))
            error_summary = _static_recalc_analysis(str(source), formula_cells)
            _, array_risk_summary = _detect_array_formula_risks(formula_cells)
            error_summary.update(array_risk_summary)
            total_errors = _summary_total(error_summary)
            phase = phase_file.read_text(encoding='utf-8') if phase_file.exists() else ''
            return {
                'status': 'success' if total_errors == 0 else 'errors_found',
                'total_errors': total_errors,
                'total_formulas': formula_count,
                'error_summary': error_summary,
                'warning': f'Calculation timed out after {timeout}s, static analysis only',
                'timed_out': True,
                'timeout_phase': phase or 'worker_start',
            }
        except Exception as e:
            return {'error': f'Timed out after {timeout}s, static analysis also failed: {e}'}
    except json.JSONDecodeError:
        return {'error': f'Invalid output from subprocess: {stdout[:200]}'}
    except Exception as e:
        return {'error': f'Calculation failed: {e}'}
    finally:
        if proc is not None and proc.poll() is None:
            _stop_recalc_worker(proc)


def _stop_recalc_worker(proc: subprocess.Popen) -> None:
    try:
        if os.name == 'posix':
            os.killpg(proc.pid, signal.SIGKILL)
        elif os.name == 'nt':
            subprocess.run(
                ['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=True,
            )
        else:
            proc.kill()
    except (OSError, subprocess.SubprocessError):
        proc.kill()

    try:
        proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description='Recalculate Excel formulas')
    parser.add_argument('filename')
    parser.add_argument('--dynamic-array', choices=('encode', 'materialize', 'preserve'), default='encode')
    parser.add_argument('--optimize', action='store_true')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    filename, dynamic_array = args.filename, args.dynamic_array
    if args.worker:
        phase_path = os.environ.get('LINGXI_RECALC_PHASE_FILE')
        phase_file = Path(phase_path) if phase_path else new_recalc_temp_file(
            filename, prefix='phase-', suffix='.txt',
        )
        timings = {}
        start = time.monotonic()
        previous = None

        def mark_phase(phase: str) -> None:
            nonlocal previous, start
            now = time.monotonic()
            if previous is not None:
                timings[previous] = round((now - start) * 1000)
            previous = phase
            start = now
            if phase_file is not None:
                phase_file.write_text(phase, encoding='utf-8')

        result = _recalc_impl(filename, dynamic_array, mark_phase, optimize=args.optimize)
        mark_phase('finished')
        result['phase_timings_ms'] = timings
        result['temporary_files_dir'] = str(phase_file.parent)
    else:
        result = recalc(filename, dynamic_array=dynamic_array, optimize=args.optimize)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
