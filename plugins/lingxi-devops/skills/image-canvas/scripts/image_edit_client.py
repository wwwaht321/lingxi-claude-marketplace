"""图片 Canvas 编辑 Public API 的 HTTP 客户端。

职责边界：
- 只调用图片编辑 Public API，不访问 V3 网关、对象存储或计费服务；
- 只向 stdout 输出一行 JSON，诊断信息写 stderr，绝不打印 SID、Cookie、Base64
  或原始网关结果。

认证与环境标识全部来自宿主注入的环境变量：
- ``TMP_LX_UUID``   → ``wps_sid`` Cookie；
- ``LINGXI_SESSION_ID`` → ``X-Cc-Session-ID``；
- ``LINGXI_GROUP_ID``   → ``X-Cc-Run-ID`` 与 ``Client-Request-Id``；
- ``LINGXI_EXEC_ENV`` → ``X-Cc-Exec-Env``（local / sandbox，**必填**：据此选择计费链路）。
- ``IMAGE_EDIT_API_BASE`` → Public API 基址（app-server 注入，禁止硬编码）。
- ``CC_REGION`` → 非空时附加 ``x_cc_region`` 查询参数，路由到当前测试分支。
"""

from __future__ import annotations

import http.client
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

# 与服务端 request_id 校验一致的字符集：UUID 十六进制 + 连字符。
_REQUEST_ID_ALPHABET = set("0123456789abcdefABCDEF-")

_DEFAULT_TIMEOUT_SECONDS = 60
# 查询是短 GET：任务接口不读输入、不调模型，30 秒足够覆盖排队与网络抖动。
_QUERY_TIMEOUT_SECONDS = 30
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024

# 错误码：CLI 与 Skill 据此区分"输入错误"与"可重试失败"。
ERROR_MISSING_ENV = "missing_environment"
ERROR_UNAVAILABLE = "api_unavailable"
ERROR_HTTP = "api_http_error"
ERROR_INVALID_RESPONSE = "invalid_api_response"

# 输入准入相关的受控原因码：服务端在 V3 detail.reason 中给出
ERROR_IMAGE_TOO_LARGE = "image_too_large"
ERROR_INVALID_ASPECT_RATIO = "invalid_aspect_ratio"
# 受理阶段的结构化原因码。与上面两项不同，它不描述「输入哪里不对」，
# 而是「本轮还能不能提交」——调用方据此让用户换一轮，而不是原样重试。
ERROR_TOO_MANY_TASKS_PER_ROUND = "too_many_tasks_per_round"
# 这些结构化原因码直接作为 error 字段输出，供 Skill 判定后续动作。
_STRUCTURED_REASONS = {
    ERROR_TOO_MANY_TASKS_PER_ROUND,
    "submission_in_progress",
    "billing_pending",
    "billing_needs_review",
    "billing_mode_unsupported",
    "request_id_conflict",
    "credit_insufficient",
    "team_credit_insufficient",
}
_SYNC_CONTROLLED_REASONS = {
    "billing_pending",
    "billing_needs_review",
    "billing_mode_unsupported",
    "request_id_conflict",
    "submission_in_progress",
    "credit_insufficient",
    "team_credit_insufficient",
    "v3_audit_rejected",
    "v3_unauthorized",
    "v3_request_failed",
    "result_validation_failed",
    "cutout_target_not_unique",
    "cutout_layers_exceeded",
    "result_persist_failed",
    "input_load_failed",
    "task_timeout",
    "task_execution_uncertain",
    "v3_rate_limited",
    "v3_unavailable",
    "v3_timeout",
    "credit_reserve_failed",
    "too_many_tasks_per_round",
    ERROR_IMAGE_TOO_LARGE,
    ERROR_INVALID_ASPECT_RATIO,
}
# 只有这些原因码允许把安全数值（宽高、上下限）写到 stderr；
_ALLOWED_INPUT_REASONS = {
    ERROR_IMAGE_TOO_LARGE,
    ERROR_INVALID_ASPECT_RATIO,
}
# detail.constraint 只接受服务端已定义的枚举值。
_ALLOWED_DETAIL_CONSTRAINTS = {
    "bytes",
    "pixels",
    "input_aspect_ratio",
}
# detail 中允许透传到 stderr 的数值字段；均为边界/度量，不含图片、Prompt 或 URL。
_ALLOWED_DETAIL_NUMERIC_FIELDS = (
    "actual_pixels",
    "max_pixels",
    "actual_bytes",
    "max_bytes",
    "width",
    "height",
    "max_ratio",
)


class ImageEditClientError(RuntimeError):
    """图片编辑调用失败。``retryable`` 供调用方判断显式恢复，不触发自动重试。"""

    def __init__(self, message: str, *, status_code: int = 0, retryable: bool = False, code: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.code = code


def _first_env(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def _api_base() -> str:
    base = _first_env("IMAGE_EDIT_API_BASE")
    if not base:
        raise ImageEditClientError(
            "缺少 IMAGE_EDIT_API_BASE，无法调用图片编辑接口",
            code=ERROR_MISSING_ENV,
        )
    base = base.rstrip("/")
    if not base.startswith("https://"):
        raise ImageEditClientError(
            "IMAGE_EDIT_API_BASE 必须是 https 地址",
            code=ERROR_MISSING_ENV,
        )
    return base


def _build_url(path: str) -> str:
    """拼接 Public API 路径，并沿用宿主的测试分支路由。"""
    url = _api_base() + path
    region = os.environ.get("CC_REGION", "").strip()
    if region:
        separator = "&" if "?" in url else "?"
        url += f"{separator}x_cc_region={urllib.parse.quote(region)}"
    return url


def _https_opener() -> urllib.request.OpenerDirector:
    """构造走系统 CA 的 opener。

    TLS 上下文必须经 HTTPSHandler 注入：``urlopen`` 的 ``context`` 参数在
    ``OpenerDirector.open`` 上不存在，混用会 TypeError。
    """
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )


def build_request_headers(request_id: str) -> dict[str, str]:
    """构造 Public API 请求头。
    """
    sid = _first_env("TMP_LX_UUID", "WPS_SID")
    if not sid:
        raise ImageEditClientError("缺少 TMP_LX_UUID 登录态，无法调用图片编辑接口", code=ERROR_MISSING_ENV)

    session_id = _first_env("LINGXI_SESSION_ID", "SESSION_ID")
    group_id = _first_env("LINGXI_GROUP_ID")
    missing = [name for name, value in (("LINGXI_SESSION_ID", session_id), ("LINGXI_GROUP_ID", group_id)) if not value]
    if missing:
        raise ImageEditClientError(
            "缺少会话/运行标识：" + ", ".join(missing),
            code=ERROR_MISSING_ENV,
        )

    if not request_id or not set(request_id) <= _REQUEST_ID_ALPHABET:
        raise ImageEditClientError("request id 非法", code=ERROR_MISSING_ENV)

    # 来源执行环境为必填头：服务端据此选择计费链路（local 走 Runtime，sandbox走技能登记）
    exec_env = _first_env("LINGXI_EXEC_ENV")
    if not exec_env:
        raise ImageEditClientError(
            "缺少 LINGXI_EXEC_ENV，无法归因本次图片编辑",
            code=ERROR_MISSING_ENV,
        )

    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Cc-Session-ID": session_id,
        "X-Cc-Run-ID": group_id,
        "X-Request-Id": request_id,
        "X-Cc-Exec-Env": exec_env,
        "X-Client-Type": "lingxi_claw",
        "Cookie": "wps_sid=" + sid,
    }


def build_request_body(
    operation: str,
    prompt: str,
    input_images: list[dict[str, Any]],
    aspect_ratio: str = "",
    canvas: dict[str, Any] | None = None,
    source: str = "",
    sync: bool = False,
) -> dict[str, Any]:
    """组装请求体：图片内容只能是裸 Base64，不接受任何模型/网关参数。

    - ``prompt`` 承载 Skill 改写后的用户意图，以 ``user_query`` 上行。
    - ``canvas`` 只承载受控 Canvas 上下文（image/mask_strokes/instruction_blocks/
      selection）；比例走顶层 ``aspect_ratio``，不在 canvas 内重复。
    - ``source`` 是本次编辑的父图引用（交付血缘），由 CLI 派生后上行；
      ``compose`` 或多个输入没有唯一父图时不传。
    - ``sync`` 为 ``True`` 时在本次 POST 内同步执行并直接返回终态结果。
    """
    body: dict[str, Any] = {
        "operation": operation,
        "user_query": prompt,
        "input_images": input_images,
    }
    if aspect_ratio:
        body["aspect_ratio"] = aspect_ratio
    if canvas:
        body["canvas"] = canvas
    if source:
        body["source"] = source
    if sync:
        body["sync"] = True
    return body


def edit_image(
    *,
    operation: str,
    prompt: str,
    input_images: list[dict[str, Any]],
    request_id: str,
    aspect_ratio: str = "",
    canvas: dict[str, Any] | None = None,
    source: str = "",
    sync: bool = False,
    timeout: float = _DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """提交一次图片编辑任务并返回 ``data`` 部分。

    走 ``POST {IMAGE_EDIT_API_BASE}/image/edit/tasks``：
    - 异步（``sync=False``）返回 ``task_id``，等待由 :func:`query_task` 完成；
    - 同步（``sync=True``）在同一 POST 内直接返回终态 ``succeeded`` 及 ``images``。
    本函数每次只发一次 POST，不自动重试。
    """
    headers = build_request_headers(request_id)
    payload = json.dumps(
        build_request_body(
            operation, prompt, input_images, aspect_ratio, canvas, source, sync=sync
        )
    ).encode("utf-8")

    # 每次提交只发一次 POST。同步提交禁止自动重试，也不应被外层重放。
    request = urllib.request.Request(
        _build_url("/image/edit/tasks"), data=payload, headers=headers, method="POST"
    )
    decoded = _send(request, timeout, sync=sync)
    return unwrap_success_envelope(decoded)


def query_task(*, task_id: str, request_id: str, timeout: float = _QUERY_TIMEOUT_SECONDS) -> dict[str, Any]:
    """查询一次任务状态，返回 ``data`` 部分。

    这是短 GET：不读取输入、不调用模型、不推进状态，也不计费。重复调用是安全的。
    ``request_id`` 只用于构造合法请求头（服务端查询不校验它），不参与幂等。
    """
    if not task_id or not task_id.isdigit():
        raise ImageEditClientError("task id 非法", code=ERROR_MISSING_ENV)

    headers = build_request_headers(request_id)
    headers.pop("Content-Type", None)
    request = urllib.request.Request(
        _build_url(f"/image/edit/tasks/{task_id}"), headers=headers, method="GET"
    )
    decoded = _send(request, timeout)
    return unwrap_success_envelope(decoded)


def _response_content_length(headers) -> int | None:
    if headers is None:
        return None
    value = headers.get("Content-Length")
    if value is None:
        return None
    try:
        length = int(value.strip())
    except (AttributeError, TypeError, ValueError):
        return None
    return length if length >= 0 else None


def _response_is_chunked(response, headers) -> bool:
    """判断响应是否由 chunked 分块定界。"""
    if bool(getattr(response, "chunked", False)):
        return True
    if headers is None:
        return False
    value = headers.get("Transfer-Encoding")
    return isinstance(value, str) and "chunked" in value.lower()


def _result_pending_error() -> ImageEditClientError:
    # 与 429 / billing_pending 共用受控待确认原因，Skill 可识别并结束本次提交。
    return ImageEditClientError("submission_in_progress", status_code=429, code=ERROR_UNAVAILABLE)


def _send(request: urllib.request.Request, timeout: float, *, sync: bool = False) -> dict[str, Any]:
    """发送请求并解析 JSON；所有传输层错误都转成结构化错误。"""
    content_length = None
    chunked = False
    try:
        with _https_opener().open(request, timeout=timeout) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
            headers = getattr(response, "headers", None)
            content_length = _response_content_length(headers)
            chunked = _response_is_chunked(response, headers)
    except urllib.error.HTTPError as error:
        raise _http_error(error, sync=sync) from None
    except urllib.error.URLError as error:
        raise ImageEditClientError(
            f"调用图片编辑接口失败：{error.reason}", retryable=not sync, code=ERROR_UNAVAILABLE
        ) from None
    except TimeoutError:
        raise ImageEditClientError("调用图片编辑接口超时", retryable=not sync, code=ERROR_UNAVAILABLE) from None
    except http.client.IncompleteRead:
        # 旧异步 POST/query 保持主干行为，直接抛出；只有同步提交把短读归入待确认。
        if sync:
            raise _result_pending_error() from None
        raise
    except (OSError, http.client.HTTPException) as error:
        # 新增的传输错误结构化只用于同步提交；旧异步继续把异常抛给原调用方。
        if not sync:
            raise
        raise ImageEditClientError(
            f"调用图片编辑接口失败：{error}", retryable=False, code=ERROR_UNAVAILABLE
        ) from None

    # 固定 Content-Length 的响应可能提前 EOF 而不抛 IncompleteRead：读取返回
    # 部分字节后直接进入 JSON 解析。同步 POST 此时无法确认服务端是否已受理，
    # 归入待确认，避免把可恢复的结果当成普通非 JSON 错误。
    if (
        sync
        and content_length is not None
        and content_length <= _MAX_RESPONSE_BYTES
        and len(raw) < content_length
    ):
        raise _result_pending_error()

    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ImageEditClientError("图片编辑接口返回内容过大", code=ERROR_INVALID_RESPONSE)

    try:
        decoded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        # 同步 POST 若既无 Content-Length 也无 chunked 定界，只能靠连接关闭判断
        # 正文结束；此时解码失败可能是半截 JSON，按结果待确认处理，避免普通错误。
        if sync and content_length is None and not chunked:
            raise _result_pending_error() from None
        raise ImageEditClientError("图片编辑接口返回了非 JSON 内容", code=ERROR_INVALID_RESPONSE) from None

    if not isinstance(decoded, dict):
        raise ImageEditClientError("图片编辑接口返回结构非法", code=ERROR_INVALID_RESPONSE)
    return decoded


def unwrap_success_envelope(decoded: dict[str, Any]) -> dict[str, Any]:
    """从 V3 成功信封中取出业务负载。

    Public API 的统一成功形状是 ``{"v7code":0,"result":"ok","data":<reply>}``
    （见 internal/middleware/v3.go）。直接读顶层字段会把每次成功都误判成
    "未返回可用图片"，因此先拆信封；若响应本身没有信封（例如未来某处直接返回
    业务体），则原样使用。
    """
    data = decoded.get("data")
    if isinstance(data, dict):
        return data
    return decoded


def _emit_input_diagnostic(detail: dict) -> None:
    """把输入准入的安全数值写到 stderr。

    只输出白名单数值字段；不含图片、Prompt、引用或签名 URL。stdout 的单行 JSON
    schema 保持不变。
    """
    parts = []
    for field in _ALLOWED_DETAIL_NUMERIC_FIELDS:
        value = detail.get(field)
        if isinstance(value, int) and not isinstance(value, bool):
            parts.append(f"{field}={value}")
    constraint = detail.get("constraint")
    if isinstance(constraint, str) and constraint in _ALLOWED_DETAIL_CONSTRAINTS:
        parts.append(f"constraint={constraint}")
    if parts:
        print("[image-canvas] input rejected: " + " ".join(parts), file=sys.stderr)


def _http_error(error: urllib.error.HTTPError, *, sync: bool = False) -> ImageEditClientError:
    """把 HTTP 错误转换为结构化错误。

    服务端 4xx 是调用方输入问题，不可重试；异步下 5xx / 429 属于暂时不可用可显式恢复；
    同步单次提交遵循 Q10 契约，一律返回 ``retryable=False``。
    """
    status = error.code
    message = f"图片编辑接口返回 HTTP {status}"
    # 受控原因码：识别成功时既作 message 也作 code，CLI 的 error 字段据此稳定输出。
    input_reason = ""
    try:
        body = error.read(_MAX_RESPONSE_BYTES)
        detail = json.loads(body.decode("utf-8"))
        if isinstance(detail, dict):
            for key in ("hint", "message", "error", "err_msg"):
                value = detail.get(key)
                if isinstance(value, str) and value.strip():
                    message = value.strip()
                    break
            # 只识别图片任务接口的受控原因码，不从本地化 hint 猜测。
            task_detail = detail.get("detail")
            if isinstance(task_detail, dict):
                reason = task_detail.get("reason")
                if isinstance(reason, str):
                    reason = reason.strip()
                if sync and reason in _SYNC_CONTROLLED_REASONS:
                    message = reason
                    input_reason = reason
                    if status == 400 and reason in _ALLOWED_INPUT_REASONS:
                        _emit_input_diagnostic(task_detail)
                elif status == 429 and reason in _STRUCTURED_REASONS:
                    # 受理阶段的受控原因：原样作为 error 字段，供 Skill 区分
                    # 「本轮已达上限」（换一轮）与「提交尚未确认」（可显式重提）。
                    message = reason
                    input_reason = reason
                elif status == 400 and reason in _ALLOWED_INPUT_REASONS:
                    # 受控原因码直接作为 error 字段输出，与既有 schema 一致。
                    message = reason
                    input_reason = reason
                    _emit_input_diagnostic(task_detail)
    except Exception:  # noqa: BLE001 - 诊断信息尽力而为，失败时保留默认文案
        pass

    retryable = False if sync else (status >= 500 or status == 429)
    return ImageEditClientError(
        message,
        status_code=status,
        retryable=retryable,
        code=input_reason or ERROR_HTTP,
    )
