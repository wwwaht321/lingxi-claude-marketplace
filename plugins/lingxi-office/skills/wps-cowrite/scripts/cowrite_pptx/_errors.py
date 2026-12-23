"""异常类型。"""

from __future__ import annotations

from typing import Any


class PptxError(RuntimeError):
    """cowrite_pptx 的异常基类。"""

    def __init__(self, message: str, *, hint: str | None = None, code: Any = None) -> None:
        super().__init__(message if not hint else "%s\n提示：%s" % (message, hint))
        self.message = message
        self.hint = hint
        self.code = code


class PptxArgError(PptxError, ValueError):
    """参数在本地校验未通过：请求没有发出，文档没有变化。"""


class PptxApiError(PptxError):
    """云端执行失败。applied 是失败前已生效的步数（不会回滚）。"""

    def __init__(self, message: str, *, hint: str | None = None, code: Any = None, applied: int | None = None) -> None:
        super().__init__(message, hint=hint, code=code)
        self.applied = applied
