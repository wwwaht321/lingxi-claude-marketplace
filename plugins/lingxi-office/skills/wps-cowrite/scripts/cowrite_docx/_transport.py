"""DOCX CLI 传输封装：参数脱敏、路由注入与动作白名单校验。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Mapping

from cowrite_local import (
    LocalSkillServerUnavailableError,
    normalize_cli_params,
    resolve_cli_route,
)

_DOC_TYPE = "docx"

_WPS_ACTIONS = frozenset({
    # 正文与格式
    "texts.content",
    "texts.count",
    "texts.range",
    "texts.search",
    "texts.replace",
    "texts.style",
    "texts.structure",
    "texts.font",
    "texts.font_batch",
    "texts.highlight",
    "texts.format",
    "texts.format_batch",
    "texts.border",
    "styles.data",
    "formulas.math",
    "xmls.insert",
    # 1.2 页面设置、分节与分隔符
    "sections.count",
    "sections.page_setup",
    "sections.section_full",
    "breaks.data",
    # 1.4 / 1.5 页眉页脚与页码
    "header_footers.header_content",
    "header_footers.footer_content",
    "header_footers.header_link_previous",
    "header_footers.footer_link_previous",
    "header_footers.different_first",
    "header_footers.different_odd_even",
    "header_footers.header_page_number",
    "header_footers.footer_page_number",
    "header_footers.header_page_number_custom",
    "header_footers.footer_page_number_custom",
    "header_footers.page_number_style",
    "header_footers.header_remove",
    "header_footers.footer_remove",
    # 1.1 表格
    "tables.count",
    "tables.range",
    "headings.heading_table",
    "tables.dimensions",
    "tables.create",
    "tables.table_full",
    "tables.cell_content",
    "tables.row_content",
    "tables.row_insert",
    "tables.column_insert",
    "tables.row",
    "tables.column",
    "tables.cell_merge",
    "tables.cell_split",
    # 1.6 图片（含环绕后浮动图）
    "images.list",
    "images.info",
    "images.count",
    "images.insert",
    "images.data",
    "images.resize",
    "images.wrap",
    "images.lock_aspect_ratio",
    "shapes.list",
    "shapes.anchor",
    "shapes.props",
    "shapes.wrap_type",
    "shapes.data",
    # 1.7 脚注与尾注
    "footnote_endnotes.footnote_list",
    "footnote_endnotes.footnote_by_paragraph",
    "footnote_endnotes.footnote_by_range",
    "footnote_endnotes.footnote_text",
    "footnote_endnotes.footnote_data",
    "footnote_endnotes.footnote_font",
    "footnote_endnotes.endnote_list",
    "footnote_endnotes.endnote_by_paragraph",
    "footnote_endnotes.endnote_by_range",
    "footnote_endnotes.endnote_text",
    "footnote_endnotes.endnote_data",
    # 1.11 列表与多级编号
    "lists.apply_with_level",
    "lists.multilevel",
    "lists.data",
    "lists.number_format",
    "lists.restart",
    "lists.remove",
    "lists.blocks",
})

_DRIVE_ACTIONS = frozenset({
    "upload_attachment",
    "download_attachment",
})


class TransportError(RuntimeError):
    def __init__(self, message: str, code: int | str | None = None):
        super().__init__(message)
        self.code = code


def _safe_message(message: object) -> str:
    text = str(message)
    for key, value in os.environ.items():
        if value and len(value) >= 6 and any(
            part in key.upper() for part in ("TOKEN", "SID", "TMP_LX", "SECRET")
        ):
            text = text.replace(value, "[REDACTED]")
    return text[:400]


def _unwrap(value: Any) -> Mapping[str, Any]:
    for _ in range(12):
        if not isinstance(value, dict):
            raise TransportError("CLI 返回了非对象响应")
        code = value.get("code", value.get("errno"))
        if code not in (None, 0, "0") or value.get("success") is False:
            raise TransportError(
                _safe_message(value.get("message") or value.get("msg") or "CLI 业务失败"),
                code,
            )
        if "data" not in value or not any(
            k in value for k in ("code", "errno", "success", "message", "msg")
        ):
            return value
        value = value["data"]
    raise TransportError("CLI 响应嵌套过深")


def _stderr_error(stderr: str) -> TransportError | None:
    # kdocs-cli can emit warnings alongside a single-line JSON error.
    for line in reversed(stderr.splitlines()):
        if not line.lstrip().startswith("{"):
            continue
        try:
            error = json.loads(line)
        except ValueError:
            continue
        code = error.get("code", error.get("errno"))
        message = error.get("message") or error.get("msg")
        if code in (None, 0, "0"):
            code = error.get("http_status") or None
        if code is not None or message:
            return TransportError(_safe_message(message or "CLI 进程失败"), code)
    return None


def _cli_path() -> str:
    configured = os.environ.get("KDOCS_CLI_PATH", "").strip()
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return str(candidate)
        raise TransportError("KDOCS_CLI_PATH 未指向有效文件")
    found = shutil.which("kdocs-cli")
    if found:
        return found
    raise TransportError("未找到 kdocs-cli；请设置 KDOCS_CLI_PATH 或 PATH")


def _resolve_cli_binary() -> str:
    """兼容外部测试对 cowrite_docx._cli_path 的 monkeypatch。"""
    for mod_name in ("cowrite_docx.cowrite_docx", "cowrite_docx"):
        mod = sys.modules.get(mod_name)
        hook = getattr(mod, "_cli_path", None) if mod is not None else None
        if callable(hook) and hook is not _cli_path:
            return hook()
    return _cli_path()


def _run_cli_command(
    service: str,
    action: str,
    params: Mapping[str, Any],
    *,
    timeout_ms: int = 30000,
    proc_timeout: int = 45,
) -> subprocess.CompletedProcess[str]:
    try:
        endpoint, host_header, app_id = resolve_cli_route(params)
    except LocalSkillServerUnavailableError as error:
        raise TransportError(str(error)) from None
    payload = normalize_cli_params(params)
    command = [_resolve_cli_binary()]
    if endpoint:
        command += ["--endpoint", endpoint]
        if host_header:
            command += ["--host", host_header]
    command += [service, action, "-", "--compact", "--timeout", str(timeout_ms)]
    # Read at invocation time; endpoint and app_id are mutually exclusive by doc ID format.
    if app_id:
        command += ["--appid", app_id]
    try:
        return subprocess.run(
            command,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=proc_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise TransportError("CLI 请求超时；写请求的完成状态未知，未自动重试") from None
    except OSError as error:
        raise TransportError("无法执行 CLI：" + _safe_message(error)) from None


def _invoke_cli(service: str, action: str, params: Mapping[str, Any]) -> Mapping[str, Any]:
    allowed = _WPS_ACTIONS if service == "wps" else _DRIVE_ACTIONS if service == "drive" else None
    if allowed is None or action not in allowed:
        raise TransportError("该动作不属于 DOCX 封装的能力范围")
    result = _run_cli_command(service, action, params)
    if result.returncode:
        error = _stderr_error(result.stderr)
        if error is not None:
            raise error
    try:
        data = _unwrap(json.loads(result.stdout))
    except (ValueError, TypeError):
        raise TransportError(
            "CLI 未返回有效 JSON：" + _safe_message(result.stderr or "空响应")
        ) from None
    if result.returncode:
        raise TransportError("CLI 进程失败：" + _safe_message(result.stderr or result.returncode))
    return data
