"""Resolve formula dependencies for array isolation and circular-reference checks."""

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque

from openpyxl.formula.tokenizer import Tokenizer, TokenizerError
from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries


_A1_REFERENCE = re.compile(
    r"(?:\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?"
    r"|\$?[A-Z]{1,3}:\$?[A-Z]{1,3}|\$?\d+:\$?\d+)", re.I,
)


def _overlaps(left, right):
    return (left[0] <= right[2] and right[0] <= left[2]
            and left[1] <= right[3] and right[1] <= left[3])


class _ReferenceResolver:
    def __init__(self, workbook, *, resolve_tables=True):
        self.workbook = workbook
        self.sheets = {name.casefold(): name for name in workbook.sheetnames}
        self.resolve_tables = resolve_tables

    def formula(self, sheet, formula, seen=frozenset()):
        # Tokenizer predates spill references. Removing only the suffix retains
        # the anchor dependency, while the caller also tracks its owned range.
        formula = re.sub(r"(\$?[A-Za-z]{1,3}\$?\d+)#", r"\1", formula)
        try:
            tokens = Tokenizer(formula if formula.startswith("=") else "=" + formula).items
        except (TokenizerError, ValueError, IndexError):
            return None
        references = []
        for token in tokens:
            if token.type == "FUNC" and token.subtype == "OPEN":
                if token.value.upper().split(".")[-1] in {"INDIRECT(", "OFFSET("}:
                    return None
            if token.type == "OPERAND" and token.subtype == "RANGE":
                resolved = self.reference(sheet, token.value, seen)
                if resolved is None:
                    return None
                references.extend(resolved)
        return references

    def reference(self, sheet, value, seen):
        if "!" in value:
            sheet, value = value.rsplit("!", 1)
            if sheet.startswith("'") and sheet.endswith("'"):
                sheet = sheet[1:-1].replace("''", "'")
        if ":" in sheet:
            first, last = sheet.split(":", 1)
            names = self.workbook.sheetnames
            first, last = self.sheets.get(first.casefold()), self.sheets.get(last.casefold())
            if first is None or last is None:
                return None
            references = []
            start, end = sorted((names.index(first), names.index(last)))
            for name in names[start:end + 1]:
                resolved = self.reference(name, value, seen)
                if resolved is None:
                    return None
                references.extend(resolved)
            return references
        sheet = self.sheets.get(sheet.casefold())
        if sheet is None:
            return None
        if _A1_REFERENCE.fullmatch(value):
            left, top, right, bottom = range_boundaries(value.upper())
            return [(sheet, (left or 1, top or 1, right or 16384, bottom or 1048576))]
        worksheet = self.workbook[sheet]
        defined = next(
            (item for names in (worksheet.defined_names, self.workbook.defined_names)
             for item in names.values() if item.name.casefold() == value.casefold()), None,
        )
        if defined is not None:
            key = (sheet, value.casefold())
            if key in seen:
                return None
            return self.formula(sheet, defined.attr_text, seen | {key})
        if "[" in value:
            if not self.resolve_tables:
                return None
            table_name = value.split("[", 1)[0]
            for source in self.workbook:
                for table in source.tables.values():
                    if table_name and table.displayName.casefold() == table_name.casefold():
                        left, top, right, bottom = range_boundaries(table.ref)
                        fields = [field for field in re.findall(r"\[([^\[\]]+)\]", value)
                                  if not field.startswith("#")]
                        if any(field.startswith("@") for field in fields):
                            return None
                        if not fields:
                            return [(source.title, (left, top, right, bottom))]
                        headers = {str(source.cell(top, col).value).casefold(): col
                                   for col in range(left, right + 1)}
                        if any(field.casefold() not in headers for field in fields):
                            return None
                        columns = [headers[field.casefold()] for field in fields]
                        return [(source.title, (min(columns), top, max(columns), bottom))]
            # Relative table references require the calling row's context.
            return None
        # Undefined names have no known cell precedents. Let the calculation
        # engine report their formula error instead of treating it as a skip.
        return []


def unverified_formula_dependents(workbook, formula_cells, unverified_arrays,
                                  dynamic_arrays, unsupported_details):
    resolver = _ReferenceResolver(workbook)
    blocked_regions = []
    for location in unverified_arrays:
        sheet, coordinate = location.rsplit("!", 1)
        cell = workbook[sheet][coordinate]
        ref = getattr(cell.value, "ref", None) or coordinate
        blocked_regions.append((sheet, range_boundaries(ref)))
    for array in dynamic_arrays:
        if array["location"] in unverified_arrays:
            sheet = array["location"].rsplit("!", 1)[0]
            blocked_regions.append((sheet, range_boundaries(array["range"])))
    blocked = set()
    for detail in unsupported_details:
        if detail.get("dependency"):
            blocked.add(tuple(detail["dependency"].rsplit("!", 1)))

    positions = defaultdict(list)
    for sheet, coordinate, _formula, _array in formula_cells:
        row, column = coordinate_to_tuple(coordinate)
        positions[sheet].append((row, column, coordinate))
    for cells in positions.values():
        cells.sort()
    reverse = defaultdict(set)
    unresolved = set()
    for sheet, coordinate, formula, _array in formula_cells:
        key = (sheet, coordinate)
        references = resolver.formula(sheet, formula)
        if references is None:
            # Dynamic/unknown references cannot establish independence. Only
            # this formula and its downstream dependents are withheld.
            blocked.add(key)
            unresolved.add(key)
            continue
        for target_sheet, bounds in references:
            if any(target_sheet == seed_sheet and _overlaps(bounds, region)
                   for seed_sheet, region in blocked_regions):
                blocked.add(key)
            cells = positions[target_sheet]
            start = bisect_left(cells, (bounds[1],))
            end = bisect_right(cells, (bounds[3], 16385, ""))
            for _row, column, precedent in cells[start:end]:
                if bounds[0] <= column <= bounds[2]:
                    reverse[(target_sheet, precedent)].add(key)
    queue = deque(blocked)
    while queue:
        for dependent in reverse[queue.popleft()] - blocked:
            blocked.add(dependent)
            queue.append(dependent)
    return blocked, unresolved


def circular_formula_cells(workbook, formula_cells):
    """Find actual cycle members among statically resolvable formula references."""
    # The isolation resolver conservatively includes table headers/totals.
    # Those bounds cannot prove a cycle in a structured table reference.
    resolver = _ReferenceResolver(workbook, resolve_tables=False)
    positions = defaultdict(list)
    graph = {(sheet, coordinate): set() for sheet, coordinate, _formula, _array in formula_cells}
    reverse = defaultdict(set)
    for sheet, coordinate in graph:
        row, column = coordinate_to_tuple(coordinate)
        positions[sheet].append((row, column, coordinate))
    for cells in positions.values():
        cells.sort()
    for sheet, coordinate, formula, _array in formula_cells:
        key = (sheet, coordinate)
        for target_sheet, bounds in resolver.formula(sheet, formula) or ():
            cells = positions[target_sheet]
            start = bisect_left(cells, (bounds[1],))
            end = bisect_right(cells, (bounds[3], 16385, ''))
            for _row, column, precedent in cells[start:end]:
                if bounds[0] <= column <= bounds[2]:
                    dependency = (target_sheet, precedent)
                    graph[key].add(dependency)
                    reverse[dependency].add(key)

    # Two iterative DFS passes avoid recursion limits on long formula chains.
    visited, order = set(), []
    for root in graph:
        if root in visited:
            continue
        visited.add(root)
        stack = [(root, iter(graph[root]))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                stack.pop()
                order.append(node)
            elif child not in visited:
                visited.add(child)
                stack.append((child, iter(graph[child])))
    visited, circular = set(), set()
    for root in reversed(order):
        if root in visited:
            continue
        visited.add(root)
        component, stack = set(), [root]
        while stack:
            node = stack.pop()
            component.add(node)
            for child in reverse[node] - visited:
                visited.add(child)
                stack.append(child)
        if len(component) > 1 or root in graph[root]:
            circular.update(component)
    return sorted(f'{sheet}!{coordinate}' for sheet, coordinate in circular)


def array_writeback_dependencies(workbook, pending, failed):
    """Withhold changed ancestors and their arrays when an array keeps old caches."""
    resolver = _ReferenceResolver(workbook)
    positions = defaultdict(list)
    owned_ranges = defaultdict(list)
    formulas = {}
    for sheet in workbook:
        for row in sheet:
            for cell in row:
                formula = getattr(cell.value, "text", cell.value)
                if not isinstance(formula, str) or not formula.startswith("="):
                    continue
                key = (sheet.title, cell.coordinate)
                formulas[key] = formula
                positions[sheet.title].append((cell.row, cell.column, key))
                ref = getattr(cell.value, "ref", None)
                if ref:
                    owned_ranges[sheet.title].append((range_boundaries(ref), key))
    for cells in positions.values():
        cells.sort()
    precedents = defaultdict(set)
    dependents = defaultdict(set)
    unresolved = set()
    for key, formula in formulas.items():
        references = resolver.formula(key[0], formula)
        if references is None:
            unresolved.add(key)
            continue
        for sheet, bounds in references:
            cells = positions[sheet]
            start = bisect_left(cells, (bounds[1],))
            end = bisect_left(cells, (bounds[3] + 1,))
            targets = {target for _, column, target in cells[start:end]
                       if bounds[0] <= column <= bounds[2]}
            targets.update(target for region, target in owned_ranges[sheet] if _overlaps(bounds, region))
            precedents[key].update(targets)
            for target in targets:
                dependents[target].add(key)
    ancestors = set(failed)
    queue = deque(failed)
    while queue:
        key = queue.popleft()
        if key in unresolved:
            # An unresolved failed reference could read any changed array.
            return set(pending)
        for precedent in precedents[key] - ancestors:
            ancestors.add(precedent)
            queue.append(precedent)
    blocked = set(ancestors)
    queue = deque(ancestors)
    while queue:
        for dependent in dependents[queue.popleft()] - blocked:
            blocked.add(dependent)
            queue.append(dependent)
    return blocked & set(pending)
