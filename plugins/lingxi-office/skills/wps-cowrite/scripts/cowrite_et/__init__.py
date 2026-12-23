"""ET editing for the active co-write document. NOT THREAD SAFE."""
from __future__ import annotations

import atexit
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

from ._cli import CLIClient

_active_wb = None
_active_file_id = ""
_active_client = None
_namespace = {}
_api_loaded = False
_LOAD_ORDER = (
    "summary.py", "_utils.py", "formatting.py", "range.py", "sheet.py",
    "pivot_table.py", "hyperlink.py", "workbook.py", "skills_registry.py",
)


def _document_id(value: str) -> str:
    text = str(value or "").strip()
    if text.startswith(("https://", "http://")):
        parsed = urlparse(text)
        host = parsed.hostname or ""
        if host != "kdocs.cn" and not host.endswith(".kdocs.cn"):
            raise ValueError("Expected a kdocs document URL")
        if not parsed.path.startswith("/l/"):
            raise ValueError("Expected a /l/ document URL")
        text = parsed.path[3:].strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise ValueError("Invalid or empty document ID")
    return text


def _load_api() -> None:
    global _api_loaded
    if _api_loaded:
        return
    for filename in _LOAD_ORDER:
        path = Path(__file__).parent / "agent_mode" / filename
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), _namespace)
    _api_loaded = True


def _flush_all() -> None:
    if _active_wb is not None:
        _active_wb._flush()
        if _active_client is not None and _active_client.dirty:
            _active_client.save_document(_active_file_id)


def _clear_all_buffers() -> None:
    if _active_wb is not None:
        _active_wb._clear_buffer()


def _install_host_hooks() -> None:
    host = sys.modules.get("__main__")
    original = getattr(host, "_run_et_workbook_hook", None)
    code = getattr(original, "__code__", None)
    # 5.15.0 imports `et`; native cowrite dispatchers use sys.modules instead.
    # Bridge its returned-error contract without claiming the `et` package name.
    if code is None or "et" not in code.co_names:
        return

    def dispatch(hook_name):
        error = original(hook_name)
        if error is not None:
            return error
        hook = {"_flush_all": _flush_all, "_clear_all_buffers": _clear_all_buffers}.get(hook_name)
        if hook is not None:
            try:
                hook()
            except Exception as exc:
                return exc
        return None

    host._run_et_workbook_hook = dispatch


def _close_document() -> None:
    global _active_wb, _active_file_id, _active_client
    if _active_wb is not None:
        _active_wb._ctx.close()
    if _active_client is not None:
        _active_client.close()
    _active_wb = None
    _active_file_id = ""
    _active_client = None


def edit(file_id: str, active_sheet: str = ""):
    """Open the context document; the client manages its local file binding."""
    global _active_wb, _active_file_id, _active_client
    document_id = _document_id(file_id)
    _install_host_hooks()
    if _active_wb is not None and _active_file_id == document_id:
        return _active_wb, _active_file_id
    sid = os.environ.get("TMP_LX_UUID") or os.environ.get("WPS_SID")
    _flush_all()
    if _active_client is not None and _active_client.dirty:
        raise RuntimeError("当前文档尚未保存，暂不能切换文档。")
    _close_document()
    _load_api()
    client = CLIClient(sid or "", document_id)
    _namespace["_bind_client"](client)
    _namespace.pop("_ctx", None)
    try:
        wb = _namespace["Workbook"](active_sheet=active_sheet or None)
        wb.sheets()
    except Exception:
        client.close()
        raise
    _active_wb, _active_file_id, _active_client = wb, document_id, client
    summarize = _namespace["summarize_workbook"]
    print(summarize(active_sheet=active_sheet))
    return wb, document_id


def generate_full_outline(class_names: list[str] | None = None) -> str:
    _load_api()
    return _namespace["get_registry"]().generate_full_outline(class_names)


atexit.register(_close_document)
__all__ = ["edit", "generate_full_outline"]
