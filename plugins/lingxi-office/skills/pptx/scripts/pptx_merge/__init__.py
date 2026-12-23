"""pptx_merge — PPTX 页面合并与一致性校验。

混合做同款用它把编辑路线的 edit_part.pptx 与生成路线的 gen_part.pptx
按目标页序合成一份成品（见 hybrid_assemble.py）。
"""

from .merge import (
    MergeOptions,
    MergeResult,
    PresentationXML,
    default_layout,
    format_plan,
    merge,
    parse_layout,
    resolve_slide_order,
)
from .opc import Package
from .validate import validate

__all__ = [
    "Package",
    "PresentationXML",
    "MergeOptions",
    "MergeResult",
    "merge",
    "parse_layout",
    "default_layout",
    "format_plan",
    "resolve_slide_order",
    "validate",
]
