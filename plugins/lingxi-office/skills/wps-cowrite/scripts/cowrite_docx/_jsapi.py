"""通用文字 JSAPI 执行器（coop exec-jsapi, office_type='w'）。

不按 _local 后缀区分或拦截文档类型：路由完全交给 cowrite_local.resolve_cli_route，
所有文档统一尝试执行；若当前服务端尚不支持文字 JSAPI，则统一转为 CapabilityError。
"""

from __future__ import annotations

import json
from typing import Any, Mapping

from cowrite_canvas import begin_canvas_edit
from cowrite_save import save_document

from ._transport import _DOC_TYPE, TransportError, _run_cli_command, _safe_message, _stderr_error
from ._types import CLIError, CapabilityError

_UNSUPPORTED_MARKERS = (
    "office_type only supports",
    "unsupported office_type",
    "unknown action",
    "unknown service",
)


def _is_unsupported_jsapi(message: str, code: int | str | None) -> bool:
    lower = message.lower()
    if any(marker in lower for marker in _UNSUPPORTED_MARKERS):
        return True
    return str(code) == "400001" and "office_type" in lower


def _parse_jsapi_stdout(stdout: str, stderr: str) -> Any:
    try:
        body = json.loads(stdout)
    except (ValueError, TypeError):
        raise CLIError("JSAPI 未返回有效 JSON：" + _safe_message(stderr or "空响应")) from None
    if not isinstance(body, dict):
        return body
    code = body.get("code", body.get("errno"))
    if code not in (None, 0, "0") or body.get("success") is False:
        message = _safe_message(body.get("message") or body.get("msg") or "JSAPI 执行失败")
        if _is_unsupported_jsapi(message, code):
            raise CapabilityError("当前文档服务暂不支持文字 JSAPI 执行（" + message + "）")
        raise CLIError(message, code)
    payload: Any = body.get("data", body)
    if isinstance(payload, dict) and "result" in payload:
        payload = payload["result"]
    if payload == "[Undefined]":
        return None
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except ValueError:
            return payload
    return payload


def exec_jsapi(
    identity: Mapping[str, str],
    js_code: str,
    *,
    write: bool = False,
    timeout_ms: int = 35000,
) -> Any:
    """执行文字 JSAPI（office_type='w'），返回解析后的业务结果。"""
    doc_id = next(iter(identity.values()))
    if write:
        begin_canvas_edit(identity, _DOC_TYPE)
    params = {**identity, "office_type": "w", "js_code": js_code}
    try:
        result = _run_cli_command(
            "coop",
            "exec-jsapi",
            params,
            timeout_ms=timeout_ms,
            proc_timeout=max(45, timeout_ms // 1000 + 10),
        )
    except TransportError as error:
        raise CLIError(str(error), error.code) from None

    try:
        if result.returncode:
            stderr_err = _stderr_error(result.stderr)
            if stderr_err is not None:
                if _is_unsupported_jsapi(str(stderr_err), stderr_err.code):
                    raise CapabilityError(
                        "当前文档服务暂不支持文字 JSAPI 执行（" + str(stderr_err) + "）"
                    )
                raise CLIError(str(stderr_err), stderr_err.code)
        parsed = _parse_jsapi_stdout(result.stdout, result.stderr)
        if result.returncode:
            raise CLIError("JSAPI 进程失败：" + _safe_message(result.stderr or result.returncode))
        if isinstance(parsed, Mapping) and parsed.get("ok") is False:
            raise CLIError(_safe_message(parsed.get("msg") or parsed.get("message") or "JSAPI 返回失败"))
        return parsed
    finally:
        if write:
            save_document(doc_id)
