"""
XLSX Skill - Excel 公式重算、工作簿结构审计与脚本化构建

CLI：
    python "$SKILL_PATH_BASH/xlsx/scripts/xlsx_cli.py" build report.py
    python "$SKILL_PATH_BASH/xlsx/scripts/xlsx_cli.py" recalc report.xlsx
    python "$SKILL_PATH_BASH/xlsx/scripts/xlsx_cli.py" audit report.xlsx

Python 模块：
    from recalc import recalc
    from audit import audit_formulas
    result = recalc("report.xlsx", timeout=60)
    audit = audit_formulas("report.xlsx")
"""

from .recalc import recalc
from .audit import audit_formulas
from .format_audit import audit_formats
from .dynamic_array import encode_dynamic_arrays, materialize_dynamic_arrays

__all__ = [
    "recalc",
    "audit_formulas",
    "audit_formats",
    "materialize_dynamic_arrays",
    "encode_dynamic_arrays",
]
