"""Registry of opt-in calculation-view optimizations."""

try:
    from .whole_column_optimization import compact_column_formulas
except ImportError:
    from whole_column_optimization import compact_column_formulas


def _sumif_arguments(count):
    return ((0, 2), (1,)) if count == 3 else None


def _sumifs_arguments(count):
    if count >= 3 and count % 2 == 1:
        return ((0, *range(1, count, 2)), tuple(range(2, count, 2)))
    return None


def _single_range_argument(count):
    return ((0,), ()) if count == 1 else None


# Every registered function must be invariant to removing a wholly empty tail.
_OPTIMIZERS = {'SUMIF': _sumif_arguments, 'SUMIFS': _sumifs_arguments,
               'SUM': _single_range_argument, 'COUNT': _single_range_argument}


def supported_functions():
    return sorted(_OPTIMIZERS)


def optimize_formulas(contents, sheet_paths):
    return compact_column_formulas(contents, sheet_paths, _OPTIMIZERS)
