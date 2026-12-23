"""Conservative whole-column compaction for an ephemeral calculation view."""

import xml.etree.ElementTree as ET

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils.cell import get_column_letter, range_boundaries

_NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'


def _reference(text, current_sheet, sheets, *, whole_column):
    if any(char in text for char in '[]#'):
        return None
    prefix, separator, address = text.rpartition('!')
    if not separator:
        address = text
        sheet = current_sheet
    else:
        sheet = prefix
        if sheet.startswith("'") and sheet.endswith("'"):
            sheet = sheet[1:-1].replace("''", "'")
        if ':' in sheet or '!' in sheet:
            return None
    sheet = sheets.get(sheet.casefold())
    if sheet is None:
        return None
    try:
        left, top, right, bottom = range_boundaries(address)
    except (ValueError, TypeError):
        return None
    if left is None or left != right or not 1 <= left <= 16384:
        return None
    if whole_column:
        if top is not None or bottom is not None or ':' not in address:
            return None
    elif top is None or top != bottom or not 1 <= top <= 1048576:
        return None
    return sheet, left, top, prefix + separator


def _scalar_cell(key, cells, sheets, memo, visiting):
    if key in memo:
        return memo[key]
    if key in visiting or len(visiting) >= 128:
        return False
    cell = cells.get(key)
    formula = cell.find(f'{_NS}f') if cell is not None else None
    if formula is None:
        return True
    if formula.attrib or not formula.text:
        return False
    try:
        tokens = [token for token in Tokenizer('=' + formula.text).items if token.type != 'WHITE-SPACE']
    except TokenizerError:
        return False
    # These outer aggregators return a scalar even when their arguments are
    # arrays. Other function calls stay on the original calculation path.
    if tokens and tokens[0].type == 'FUNC' and tokens[0].value.upper() in {
        'SUM(', 'MIN(', 'MAX(', 'AVERAGE(', 'COUNT(', 'COUNTA(',
    }:
        depth = 0
        for index, token in enumerate(tokens):
            depth += int(token.subtype == 'OPEN') - int(token.subtype == 'CLOSE')
            if depth == 0:
                memo[key] = index == len(tokens) - 1
                return memo[key]
        return False
    visiting.add(key)
    safe = bool(tokens)
    for token in tokens:
        if token.type in {'FUNC', 'ARRAY', 'SEP'}:
            safe = False
            break
        if token.type.startswith('OPERATOR') and token.value not in {
            '+', '-', '*', '/', '^', '&', '=', '<>', '<', '>', '<=', '>=', '%',
        }:
            safe = False
            break
        if token.type == 'OPERAND' and token.subtype == 'RANGE':
            ref = _reference(token.value, key[0], sheets, whole_column=False)
            if ref is None or not _scalar_cell(ref[:3], cells, sheets, memo, visiting):
                safe = False
                break
    visiting.remove(key)
    memo[key] = safe
    return safe


def compact_column_formulas(contents, sheet_paths, optimizers):
    """Compact registered standalone functions with scalar cached criteria.

    The removed tail contains no cell records in any referenced column.
    Formula-bearing criteria remain on the original path: their runtime array
    shape cannot be established from a previous cached value.
    """
    roots = {sheet: ET.fromstring(contents[path]) for sheet, path in sheet_paths.items()
             if path in contents}
    sheets = {sheet.casefold(): sheet for sheet in roots}
    cells = {}
    last_rows = {}
    for sheet, root in roots.items():
        for cell in root.findall(f'{_NS}sheetData/{_NS}row/{_NS}c'):
            coordinate = cell.get('r', '')
            try:
                col, row, right, bottom = range_boundaries(coordinate)
            except ValueError:
                continue
            if None in (col, row, right, bottom) or col != right or row != bottom:
                continue
            cells[sheet, col, row] = cell
            # Including style-only cells is conservative, and avoids relying on
            # worksheet dimension metadata or stale formula caches for bounds.
            last_rows[sheet, col] = max(last_rows.get((sheet, col), 1), row)

    changed = set()
    report = []
    scalar_memo = {}
    scalar_columns = {}
    for (sheet, _col, _row), cell in cells.items():
        formula = cell.find(f'{_NS}f')
        if formula is None or not formula.text or formula.attrib:
            continue
        try:
            tokens = [token for token in Tokenizer('=' + formula.text).items
                      if token.type != 'WHITE-SPACE']
        except TokenizerError:
            continue
        if (len(tokens) < 3 or len(tokens) % 2 != 1
                or (tokens[0].type, tokens[0].subtype) != ('FUNC', 'OPEN')
                or (tokens[-1].type, tokens[-1].subtype) != ('FUNC', 'CLOSE')
                or any((token.type, token.subtype) != ('SEP', 'ARG') for token in tokens[2:-1:2])
                or any((token.type, token.subtype) != ('OPERAND', 'RANGE') for token in tokens[1:-1:2])):
            continue
        function = tokens[0].value[:-1].upper()
        optimizer = optimizers.get(function)
        arguments = tokens[1:-1:2]
        layout = optimizer(len(arguments)) if optimizer else None
        if layout is None:
            continue
        ranges, criteria = layout
        refs = [_reference(token.value, sheet, sheets, whole_column=index in ranges)
                for index, token in enumerate(arguments)]
        if any(ref is None for ref in refs):
            continue
        if any((sheet, _col) == refs[index][:2] for index in ranges):
            # Preserve direct circular references on the original engine path.
            continue
        if not all(_cached_criterion(cells.get(refs[index][:3])) for index in criteria):
            continue
        for index in ranges:
            ref = refs[index]
            column_key = ref[:2]
            if column_key not in scalar_columns:
                scalar_columns[column_key] = all(
                    _scalar_cell(key, cells, sheets, scalar_memo, set())
                    for key in cells if key[:2] == column_key)
        if not all(scalar_columns[refs[index][:2]] for index in ranges):
            continue
        end = max(last_rows.get(refs[index][:2], 1) for index in ranges)
        if end >= 1048576:
            continue
        for index in ranges:
            ref = refs[index]
            column = get_column_letter(ref[1])
            arguments[index].value = f'{ref[3]}${column}$1:${column}${end}'
        formula.text = ''.join(token.value for token in tokens)
        changed.add(sheet)
        report.append({'function': function, 'location': f"{sheet}!{cell.get('r')}", 'range_end_row': end})
    for sheet in changed:
        contents[sheet_paths[sheet]] = ET.tostring(roots[sheet], encoding='utf-8', xml_declaration=True)
    return report


def _cached_criterion(value):
    if (value is None or value.find(f'{_NS}f') is not None
            or value.get('t', 'n') not in {'n', 'b', 's', 'str', 'inlineStr'}
            or (value.find(f'{_NS}v') is None and value.find(f'{_NS}is') is None)):
        return False
    cached = value.find(f'{_NS}v')
    return value.get('t', 'n') not in {'n', 'b', 's'} or (cached is not None and cached.text is not None)
