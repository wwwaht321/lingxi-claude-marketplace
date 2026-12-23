#!/usr/bin/env python3
"""image-canvas CLI —— 调用图片编辑 Public API。

用法：

    # Canvas 单图编辑：宿主落盘上下文文件，Skill 显式传 --canvas-context 读取
    python "$SKILL_PATH_BASH/image-canvas/scripts/cli.py" edit \
      --input file:///C:/Users/me/a.png \
      --operation erase \
      --prompt "<Skill 改写后的用户意图>"

    # 通用跨图合成：输入顺序即 Prompt 中的图号
    python "$SKILL_PATH_BASH/image-canvas/scripts/cli.py" edit \
      --input sandbox:///home/lingxi/workspace/a.png \
      --input https://lingxi.wps.cn/api/aioffice/v1/short_link/xxx \
      --operation compose \
      --prompt "<Skill 改写后的用户意图>"

输入引用形态（由前端/宿主原样传入）：

    file:///C:/Users/me/a.png     本机文件（Windows）
    file:///Users/me/a.png        本机文件（macOS/Linux）
    sandbox:///home/lingxi/w/a.png 云沙箱文件
    https://host/path              网络图片或服务端短链
    裸绝对路径                    上述两种路径的省略写法

CLI 只做形态归一化与字节读取；具体能读到哪些图片由宿主与用户选择决定。

职责边界：
- CLI 不解析 bbox、instruction_blocks 或画笔轨迹，不生成蒙版、不校验像素；
  这些全部由 Public API 完成。
- CLI 只做命名参数校验、图片读取与 Base64 编码、上下文 JSON 转发。
- submit 每次只发一次 POST，不自动重试；失败回显 request_id，由调用方决定
  是否用 --request-id 显式重提同一提交。省略该参数才生成新 ID。
- 普通 query 只查一次；query --watch 可以轮询 GET，但不会重新 submit。
- stdout 只有一行 JSON；诊断写 stderr，且不含 SID / Cookie / Base64。
"""

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import os
import posixpath
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import warnings
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import image_edit_client  # noqa: E402
import image_prepare  # noqa: E402

# 单张输入图片上限：与服务端一致（10 MiB）。
# _MAX_INPUT_BYTES 是**提交预算**：送给服务端的每张图不能超过它。
_MAX_INPUT_BYTES = 10 * 1024 * 1024
# _MAX_SOURCE_BYTES 是**原料读取预算**：单图操作允许读取更大的原文件，再由image_prepare 转成符合提交预算的工作图
_MAX_SOURCE_BYTES = 30_000_000
# Canvas 上下文文件上限：只含轨迹/区域/比例，正常远小于此值。
_MAX_CANVAS_CONTEXT_BYTES = 1024 * 1024
# Canvas image.ref 上限：与服务端 _agentRuntimeImageEditMaxRefBytes 保持一致。
_MAX_CANVAS_REF_BYTES = 2048
_URL_TIMEOUT_SECONDS = 60

# Canvas 固定单图；compose 为二至三张有序输入。
_SINGLE_IMAGE_OPERATIONS = frozenset({"cutout", "enhance", "ratio", "erase", "edit"})
_ALLOWED_OPERATIONS = _SINGLE_IMAGE_OPERATIONS | {"compose"}
_MAX_COMPOSE_IMAGES = 3

# 环境变量名（宿主注入）。
_ENV_API_BASE = "IMAGE_EDIT_API_BASE"
# 工作区根：状态文件从它派生，Skill 不能传任意路径。
_ENV_WORKSPACE_DIR = "WORKSPACE_DIR"
# 固定上下文文件相对路径：由宿主按轮写入，Skill 自己拼绝对路径传 --canvas-context。
_CANVAS_CONTEXT_REL_PATH = ".lingxi/canvas/image_edit_context.json"

# 轮询间隔完全由服务端 retry_after_ms 决定，这里只是缺失时的兜底与上界保护。
_MIN_WAIT_SECONDS = 1.0
_MAX_WAIT_SECONDS = 60.0
# watcher 最大轮询次数：30 分钟排队 + 12 分钟执行，按 10 秒上限约需 252 轮。
_MAX_WATCH_ITERATIONS = 400
# watcher 的总等待上限：轮询次数乘单次 HTTP 超时不是有效预算上限（单次 GET
# 本身可能挂 30 秒），必须以单调时钟按总时长收敛。
_MAX_WATCH_SECONDS = 45 * 60
# 连续传输层失败上限：达到后停止并提示稍后重查，不谎报模型失败。
_MAX_CONSECUTIVE_FAILURES = 5

# 终态集合：只有这两个状态不再需要轮询。
_TERMINAL_STATUSES = frozenset({"succeeded", "failed"})

# 状态文件保留期：服务端任务 Hash 的查询窗口是 1 小时，过期后也查不到。
_STATE_TTL_SECONDS = 3600.0

# 易变字段：每次快照整组覆盖，避免旧错误残留到终态；其余均为提交元数据。
_STATE_VOLATILE_KEYS = ("status", "images", "error", "retry_after_ms")

# 输出协议标识。宿主据此把本 CLI 的 JSON 与其他技能（如 speech-to-text 的
# ``ok + data`` 信封，同样带 task_id 与 succeeded 终态）区分开，避免误识别。
# 新增字段向后兼容：只读 ``ok`` / ``data`` 的老调用方不受影响。
_SCHEMA = "image-canvas/v1"

# ``C:`` / ``c:`` 开头的 Windows 绝对路径；必须在协议解析前识别，否则会被
# 当成 scheme == "C"。
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
# ``scheme:rest`` 形式；rest 可能为空（如 ``file:``）。
_SCHEME_RE = re.compile(r"^(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*):(?P<rest>.*)$", re.DOTALL)


def _fail(
    message: str,
    *,
    status_code: int = 400,
    retryable: bool = False,
    request_id: str = "",
) -> int:
    """输出一行失败 JSON 并返回退出码。

    ``request_id`` 在 submit 路径上必须回显：调用方用**同一个** ID 重发才是幂等的，
    用新 ID 重发会变成一次全新的、会再次计费的编辑。
    """
    payload = {
        "schema": _SCHEMA,
        "ok": False,
        "error": message,
        "status_code": status_code,
        "retryable": retryable,
    }
    if request_id:
        payload["request_id"] = request_id
    print(json.dumps(payload, ensure_ascii=False))
    return 1


def _succeed(data: dict) -> int:
    print(json.dumps({"schema": _SCHEMA, "ok": True, "data": data}, ensure_ascii=False))
    return 0


def _succeed_with_request_id(request_id: str, data: dict) -> int:
    """submit 成功时在顶层回显 request_id，供调用方复用同一 ID 重试。"""
    print(
        json.dumps(
            {"schema": _SCHEMA, "ok": True, "request_id": request_id, "data": data},
            ensure_ascii=False,
        )
    )
    return 0


def _diagnose(message: str) -> None:
    """诊断只写 stderr；调用方保证消息已脱敏。"""
    print(message, file=sys.stderr)


# ── 输入图片 ─────────────────────────────────────────────────────────────────


def _is_public_host(host: str) -> bool:
    """拒绝环回 / 私网 / 链路本地地址，避免把 CLI 当成 SSRF 跳板。"""
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        try:
            parsed = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if parsed.is_private or parsed.is_loopback or parsed.is_link_local or parsed.is_reserved:
            return False
    return True


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """禁止重定向，避免被引导到未校验的目标。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102, ANN001
        return None


def _https_opener() -> urllib.request.OpenerDirector:
    """构造只信任系统 CA、且不跟随重定向的 opener。

    TLS 上下文必须通过 HTTPSHandler 注入：OpenerDirector.open() 不接受
    context 参数（只有 urllib.request.urlopen 接受），直接传会 TypeError。
    """
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        _NoRedirect(),
    )


def load_url_image(url: str, *, max_bytes: int = _MAX_INPUT_BYTES) -> bytes:
    """下载 https 图片：限制协议、私网目标、重定向与大小。

    服务端短链（``/api/aioffice/v1/short_link/<key>``）走的就是这条路：它是
    ``jsonapiWithoutLogin`` 接口，无需 Cookie，直接代理图片字节。
    """
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise ValueError("--input https 地址: 只接受 https 地址")
    if not _is_public_host(parsed.hostname or ""):
        raise ValueError("--input https 地址: 目标主机不可用")

    request = urllib.request.Request(url, method="GET")
    try:
        with _https_opener().open(request, timeout=_URL_TIMEOUT_SECONDS) as response:
            data = response.read(max_bytes + 1)
    except urllib.error.HTTPError as error:
        raise ValueError(f"--input https 地址: 下载失败（HTTP {error.code}）") from None
    except (urllib.error.URLError, TimeoutError, ssl.SSLError):
        raise ValueError("--input https 地址: 下载失败") from None

    if len(data) > max_bytes:
        raise ValueError(
            f"--input https 地址: 图片超过 CLI 输入读取上限"
            f"（{max_bytes // (1024 * 1024)} MiB），请压缩或换用小图"
        )
    if not data:
        raise ValueError("--input https 地址: 图片内容为空")
    return data


def _normalize_path(raw: str) -> str:
    """把路径规范化为可比较的绝对路径字符串。

    - 反斜杠统一为正斜杠；
    - Windows 盘符统一大写，后半段用 POSIX 规则折叠 ``.``/``..``；
    - 其余路径补前导 ``/`` 后折叠。

    只做纯字符串运算，不访问文件系统，因此在任何平台上对同一输入都得到同一
    结果——白名单比较不会因操作系统不同而误判。
    """
    candidate = raw.strip().replace("\\", "/")
    if _WINDOWS_DRIVE_RE.match(candidate):
        drive = candidate[:2].upper()
        tail = candidate[2:]
        tail = posixpath.normpath("/" + tail.lstrip("/"))
        return drive + tail
    if not candidate.startswith("/"):
        candidate = "/" + candidate
    return posixpath.normpath(candidate)


def _decode_uri_path(body: str) -> str:
    """把 ``file:`` / ``sandbox:`` 的 path 段从 percent-encoding 解回文件系统路径。

    URI 的 path 段按 RFC 3986 必须 percent-encode（``&`` → ``%26``、空格 → ``%20``），
    调用方按 URI 语义编码是正确做法；若不在这里解码，就会拿 ``%26`` 当字面量去找
    文件，报出「文件不可读」这种与真实原因无关的错误。

    只对带 ``file:`` / ``sandbox:`` scheme 的引用解码：裸路径是宿主直接给出的
    文件系统路径，其中的 ``%`` 就是文件名的一部分，动它会读错文件。
    用 ``errors="replace"`` 而不是严格模式：非法转义序列保留原字节，宁可让
    后续的「文件不存在」报错，也不要把一个可诊断的错误变成解码异常。
    """
    return urllib.parse.unquote(body, encoding="utf-8", errors="replace")


def normalize_ref(spec: str) -> tuple[str, str]:
    """把 ``--input`` 引用解析成 ``(kind, value)``。

    ``kind`` 为 ``"path"`` 或 ``"url"``；``path`` 的 value 已规范化，可直接
    比较并用于打开文件，``url`` 的 value 是原样字符串（URL 大小写敏感，不能
    改写）。无法识别的形态一律抛错，不猜测。
    """
    spec = spec.strip()
    if not spec:
        raise ValueError("--input 为空")

    # 先认 Windows 盘符，避免被 :（scheme）正则误吞。
    if _WINDOWS_DRIVE_RE.match(spec):
        return "path", _normalize_path(spec)

    match = _SCHEME_RE.match(spec)
    if not match:
        return "path", _normalize_path(spec)

    scheme = match.group("scheme").lower()
    rest = match.group("rest")
    if scheme in ("http", "https"):
        return "url", spec
    if scheme in ("file", "sandbox"):
        # file:///C:/x、file:/home/x、sandbox:///home/x 都是「去掉 scheme 与
        # 全部前导斜杠」；POSIX 形态在 _normalize_path 里补回根斜杠。
        body = rest.lstrip("/")
        if not body:
            raise ValueError(f"--input 缺少路径：{spec[:120]}")
        # 先解码再规范化：编码后的 ``%2E%2E`` 必须和裸 ``..`` 一样被折叠，
        # 两种写法不能走出两条不同的路径。
        return "path", _normalize_path(_decode_uri_path(body))
    raise ValueError(f"--input 不支持的类型：{spec[:120]}")


def load_input_image(spec: str, *, max_bytes: int = _MAX_INPUT_BYTES) -> bytes:
    """加载一张输入图片：本机文件、沙箱文件或 https 图片。

    ``max_bytes`` 是读取预算，不是提交预算：单图操作允许读入更大的原文件，交给
    image_prepare 转成工作图；compose 保持与服务端一致的 10 MiB。
    """
    kind, value = normalize_ref(spec)

    if kind == "path":
        path = Path(value).expanduser()
        if not path.is_file():
            # 必须给出完整路径：只报 basename 时，多级路径里的 percent-encoding、
            # 空格或软链问题都无法从错误里看出来，调用方只能另外去 ls 一遍。
            # 同时提示 sandbox:/// 的语义：它已被解析成该绝对路径，不存在就不要
            # 换 scheme 重试，应核对工作区内的真实路径。
            raise ValueError(
                f"--input 文件不可读（{path}）；"
                "该引用已按绝对路径解析（sandbox:///x 等价于 /x，不是工作区相对路径）"
            )
        data = _read_file_limited(path, max_bytes)
    else:
        data = load_url_image(value, max_bytes=max_bytes)

    if not data:
        raise ValueError("--input 图片内容为空")
    if len(data) > max_bytes:
        raise ValueError(
            f"--input 图片超过 CLI 输入读取上限（{max_bytes // (1024 * 1024)} MiB）"
            "，请压缩或换用小图"
        )
    return data


def _read_file_limited(path: Path, max_bytes: int) -> bytes:
    """有限量读取本地文件，避免先无界读出再检查。"""
    with path.open("rb") as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(
            f"--input 文件超过 CLI 输入读取上限（{max_bytes // (1024 * 1024)} MiB）"
            "，请压缩或换用小图"
        )
    return data


# ── Canvas 上下文 ────────────────────────────────────────────────────────────


def resolve_canvas_context_path(cli_value: str | None) -> str:
    """解析上下文文件路径。

    只接受命令行显式传入的 ``file:<path>``：Canvas 上下文含用户选区与轨迹，
    谁想用就自己指明，不靠环境变量隐式兜底。这样本轮有没有 Canvas 完全由
    调用方决定，不存在跨轮继承的可能。
    """
    if not cli_value:
        return ""
    prefix, separator, value = cli_value.partition(":")
    if not separator or not value:
        raise ValueError("--canvas-context 格式非法（应为 file:<path>）")
    if prefix != "file":
        raise ValueError("--canvas-context 只接受 file:<path>")
    return value


def load_canvas_context(path: str) -> dict:
    """读取并做基础解析的 Canvas 上下文。

    这里只保证"是一个 JSON 对象"；字段语义（轨迹范围、bbox、区域绑定）由
    Public API 校验——CLI 不做第二套业务规则，避免两处规则漂移。
    """
    if not path:
        raise ValueError("缺少 Canvas 上下文：未提供 --canvas-context")
    context_path = Path(path).expanduser()
    if not context_path.is_file():
        raise ValueError("--canvas-context 指向的上下文文件不可读")
    if context_path.stat().st_size > _MAX_CANVAS_CONTEXT_BYTES:
        raise ValueError("--canvas-context 文件超过大小上限")
    try:
        payload = json.loads(context_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("--canvas-context 不是合法 JSON") from None
    if not isinstance(payload, dict):
        raise ValueError("--canvas-context 必须是 JSON 对象")
    return payload


def require_matching_operation(context: dict, operation: str) -> None:
    """要求 Canvas 上下文携带 operation 且与 --operation 一致。

    操作由前端在用户点击时就已确定（例如进入抠图面板），是用户意图的一部分。
    若允许模型自行改写，用户请求的是抠图、实际却跑成擦除，而服务端无从发现
    不一致；缺该字段同样放行模型自选操作，因此一并拒绝。
    """
    if not isinstance(context, dict):
        raise ValueError("Canvas 上下文必须是 JSON 对象")
    context_operation = context.get("operation")
    if not isinstance(context_operation, str) or not context_operation.strip():
        raise ValueError(
            "Canvas 上下文缺少 operation 字段；无法确认用户在 Canvas 中选择的操作，"
            "请让用户重新在 Canvas 中发起编辑"
        )
    context_operation = context_operation.strip()
    if context_operation != operation:
        raise ValueError(
            f"Canvas 上下文的操作是 {context_operation!r}，与 --operation {operation!r} 不一致；"
            "请按用户在 Canvas 中选择的操作执行，不要自行更改"
        )


def canvas_context_aspect_ratio(context: dict) -> str:
    """从 Canvas 上下文取出 ratio 的目标比例。

    agent_input 侧的比例属于前端 Canvas 状态（canvas_image_edit.aspect_ratio）；
    Public API 只认顶层 aspect_ratio。因此由 CLI 做这一次层间映射，不允许模型
    另外传一个 --aspect-ratio 与上下文冲突。
    """
    if not isinstance(context, dict):
        return ""
    value = context.get("aspect_ratio")
    return value.strip() if isinstance(value, str) else ""


def build_canvas_payload(context: dict, operation: str, aspect_ratio: str) -> dict:
    """把 Canvas 上下文裁剪成 Public API 接受的结构。

    只转发与当前操作相关的字段；比例走顶层 aspect_ratio，不在 canvas 内重复。
    ``image.ref`` 必须原样转发：服务端把它快照为 Task.Source，交付时作为结果组件
    的 ``source`` 回传，前端据此匹配父图。丢弃它等于丢掉整条图片血缘。
    """
    payload: dict = {}
    image = context.get("image")
    if isinstance(image, dict):
        payload["image"] = {
            "ref": image.get("ref") or "",
            "width": image.get("width", 0),
            "height": image.get("height", 0),
        }

    if operation == "erase":
        payload["mask_strokes"] = context.get("mask_strokes") or []
    elif operation == "edit":
        payload["instruction_blocks"] = context.get("instruction_blocks") or ""
    _ = aspect_ratio  # 比例不写回 canvas，避免两处字段冲突
    return payload


def prepare_inputs_for_upload(
    operation: str,
    raw_inputs: list[bytes],
    canvas_payload: dict | None,
    *,
    diagnose: bool = True,
) -> tuple[list[bytes], dict | None]:
    """对超过提交预算的单图做提交前适配，并同步改写 Canvas 尺寸与 bbox。

    只有**单图操作**参与：compose 不在本期范围，超出 10 MiB 仍按原规则拒绝。
    ``diagnose=False`` 用于同步提交：云沙箱会合并 stdout/stderr，任何诊断行都会
    破坏宿主对单行成功信封的解析。
    """
    if operation not in _SINGLE_IMAGE_OPERATIONS or len(raw_inputs) != 1:
        return raw_inputs, canvas_payload

    original = raw_inputs[0]
    if not image_prepare.needs_prepare(original):
        return raw_inputs, canvas_payload

    try:
        if diagnose:
            prepared = image_prepare.prepare_for_upload(original)
        else:
            # 云沙箱合并 stdout/stderr，Pillow 的非致命警告会破坏单行成功信封。
            # 只在同步提交的大图适配内局部抑制，异步诊断和失败异常保持原行为。
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                prepared = image_prepare.prepare_for_upload(original)
    except image_prepare.PrepareError as error:
        raise ValueError(str(error)) from error

    if canvas_payload is not None:
        image = canvas_payload.get("image")
        if isinstance(image, dict):
            declared = (image.get("width", 0), image.get("height", 0))
            actual = (prepared.source_width, prepared.source_height)
            if declared != actual:
                raise ValueError(
                    f"Canvas 声明尺寸 {declared[0]}x{declared[1]} 与原图实际尺寸 "
                    f"{actual[0]}x{actual[1]} 不一致，请让用户重新选中图片"
                )
            image["width"] = prepared.width
            image["height"] = prepared.height

        blocks = canvas_payload.get("instruction_blocks")
        if isinstance(blocks, str) and blocks:
            try:
                canvas_payload["instruction_blocks"] = image_prepare.rewrite_instruction_bboxes(
                    blocks,
                    prepared.source_width,
                    prepared.source_height,
                    prepared.width,
                    prepared.height,
                )
            except image_prepare.PrepareError as error:
                raise ValueError(str(error)) from error

    # 安全诊断只写 stderr：stdout 必须保持既有单行信封。同步提交不输出诊断，
    # 避免云沙箱合并输出时破坏成功信封导致宿主漏发卡。
    if diagnose:
        _diagnose(
            f"大图已适配：{prepared.source_width}x{prepared.source_height}"
            f" → {prepared.width}x{prepared.height}，"
            f"{len(original)} → {prepared.encoded_bytes} 字节"
        )
    return [prepared.data], canvas_payload


def canvas_context_image_ref(context: dict) -> str:
    """取出 Canvas 上下文里的当前图片引用，并校验它的基本形态。

    这是交付血缘的唯一来源，必须非空、无首尾空白、不超过上限，且不能是 data URL
    （上下文只允许可直接消费的引用）。
    """
    image = context.get("image")
    if not isinstance(image, dict):
        raise ValueError("Canvas 上下文缺少 image 字段；无法确认当前编辑的图片")
    ref = image.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError(
            "Canvas 上下文缺少 image.ref；无法确认当前图片，请让用户重新在 Canvas 中选中图片"
        )
    if ref != ref.strip():
        raise ValueError("Canvas 上下文的 image.ref 含首尾空白，请让用户重新选中图片")
    if len(ref.encode("utf-8")) > _MAX_CANVAS_REF_BYTES:
        raise ValueError("Canvas 上下文的 image.ref 超过长度上限")
    if ref.startswith("data:"):
        raise ValueError("Canvas 上下文的 image.ref 不能是 data URL")
    return ref


def require_matching_input(specs: list[str], image_ref: str) -> None:
    """要求唯一 ``--input`` 与 Canvas ``image.ref`` 指向同一图片。

    比较用 ``normalize_ref`` 的 ``(kind, value)``，因此 ``sandbox:///x``、
    ``file:/x``、``file:///x`` 和裸 ``/x`` 互相等价。真实不一致必须拒绝：否则实际
    编辑的是 B，而结果会挂到 A 下面，编辑链被错误连接。
    """
    if len(specs) != 1:
        raise ValueError("Canvas 操作只接受一张当前图片")
    ref_kind, ref_value = normalize_ref(image_ref)
    input_kind, input_value = normalize_ref(specs[0])
    if ref_kind != input_kind or ref_value != input_value:
        raise ValueError(
            "--input 与 Canvas 上下文的 image.ref 不是同一张图片；"
            "请使用 Canvas 上下文中的 image.ref 作为 --input，不要改写引用或切换图片"
        )


def derive_source(canvas_ref: str, specs: list[str]) -> str:
    """派生本次任务的**顶层** ``source``（普通 Agent 单图编辑的父图引用）。

    Canvas 轮次必须返回空串：它的父图引用唯一来源是 ``canvas.image.ref``，
    Public API 会从那里写入 ``Task.Source``。同时上传顶层 ``source`` 会被服务端
    拒绝（"source must not be provided with a canvas context"），因此这里绝不能
    把 ``image.ref`` 再复制成顶层字段。

    - Canvas 轮次 → 空串（父图走 canvas.image.ref）。
    - 普通 Agent 单图编辑 → 实际消费的唯一 ``--input``：同一张原图的多项操作共享
      同一个 source，而同轮两张不同原图各带自己的 source，不会串图。
    - ``compose`` 有多个输入、没有唯一父图 → 空串。

    返回值除首尾空白外不做任何改写：它要与历史交付 URL 做字符串比较，路径/URL 归一化
    会让匹配失败。无法派生时返回空串，结果按独立根图片处理（不是提交失败）。
    """
    if canvas_ref:
        # Canvas 的 source 由 canvas.image.ref 承载，不重复上传顶层字段。
        return ""
    if len(specs) != 1:
        return ""
    source = specs[0].strip()
    if not source or len(source.encode("utf-8")) > _MAX_CANVAS_REF_BYTES:
        return ""
    return source


# ── 校验 ─────────────────────────────────────────────────────────────────────


def validate_request(operation: str, specs: list[str], canvas_path: str) -> None:
    """在读取图片之前校验参数组合。"""
    if operation not in _ALLOWED_OPERATIONS:
        raise ValueError(f"--operation 不支持：{operation!r}")

    count = len(specs)
    if count == 0:
        raise ValueError("至少需要一个 --input")
    if operation in _SINGLE_IMAGE_OPERATIONS and count != 1:
        raise ValueError(f"{operation} 只允许 1 张输入图片")
    if operation == "compose":
        if count < 2:
            raise ValueError("compose 至少需要 2 张输入图片")
        if count > _MAX_COMPOSE_IMAGES:
            raise ValueError(f"compose 最多 {_MAX_COMPOSE_IMAGES} 张输入图片")
        if canvas_path:
            raise ValueError("compose 不接受 --canvas-context")


def _new_request_id() -> str:
    """每次 submit 生成一个新 UUID。查询不消耗新的 request id。"""
    return str(uuid.uuid4())


def _interval_to_wait(retry_after_ms: int) -> float:
    """把服务端的 retry_after_ms 转成等待秒数，并做客户端上界保护。"""
    if retry_after_ms <= 0:
        return _MIN_WAIT_SECONDS
    return min(max(retry_after_ms / 1000.0, _MIN_WAIT_SECONDS), _MAX_WAIT_SECONDS)


def _sync_submit_payload(task_id: str, data: dict, default_operation: str) -> dict | None:
    """校验同步 POST 返回的终态结果并归一化为 stdout payload。"""
    if not task_id.isdigit():
        return None
    status = str(data.get("status") or "").strip()
    if status != "succeeded":
        return None
    raw_images = data.get("images")
    if not isinstance(raw_images, list) or not raw_images:
        return None
    images: list[dict] = []
    for item in raw_images:
        if not isinstance(item, dict):
            return None
        entry = _image_entry(item)
        if not str(entry.get("url") or "").strip():
            return None
        images.append(entry)
    operation = str(data.get("operation") or default_operation or "").strip()
    if not operation:
        return None
    payload: dict = {
        "task_id": task_id,
        "status": "succeeded",
        "execution_mode": "sync",
        "operation": operation,
        "images": images,
    }
    source = str(data.get("source") or "").strip()
    if source:
        payload["source"] = source
    return payload


def run_submit(args: argparse.Namespace) -> int:
    """提交任务；异步返回 task_id，同步返回完整图片结果或受控失败。"""
    specs = args.input or []
    request_id = args.request_id or _new_request_id()
    # 只由是否显式传 --sync 决定请求正文；旧调用省略时保持异步协议。
    sync_mode = bool(getattr(args, "sync", False))
    canvas_payload: dict | None = None
    aspect_ratio = args.aspect_ratio or ""
    canvas_ref = ""
    try:
        validate_request(args.operation, specs, args.canvas_context or "")

        # Canvas 上下文与引用一致性必须先校验：这样不一致时既不会读错图片，
        # 也不会创建任务、计费或写状态文件。
        if args.canvas_context:
            context = load_canvas_context(resolve_canvas_context_path(args.canvas_context))
            require_matching_operation(context, args.operation)
            canvas_ref = canvas_context_image_ref(context)
            require_matching_input(specs, canvas_ref)
            if args.operation == "ratio":
                context_ratio = canvas_context_aspect_ratio(context)
                if aspect_ratio and context_ratio and aspect_ratio != context_ratio:
                    raise ValueError("--aspect-ratio 与 Canvas 上下文中的比例冲突")
                aspect_ratio = context_ratio or aspect_ratio
            canvas_payload = build_canvas_payload(context, args.operation, aspect_ratio)

        if args.operation == "ratio" and not aspect_ratio:
            raise ValueError("ratio 必须提供 --aspect-ratio 或包含比例的 Canvas 上下文")

        # 单图操作允许读入更大的原文件（_MAX_SOURCE_BYTES），再由 image_prepare
        # 转成符合服务端提交预算的工作图；compose 保持 10 MiB 不扩大。
        read_budget = (
            _MAX_SOURCE_BYTES
            if args.operation in _SINGLE_IMAGE_OPERATIONS
            else _MAX_INPUT_BYTES
        )
        raw_inputs = [load_input_image(spec, max_bytes=read_budget) for spec in specs]
        raw_inputs, canvas_payload = prepare_inputs_for_upload(
            args.operation, raw_inputs, canvas_payload, diagnose=not sync_mode
        )
        input_images = [
            {"content": base64.b64encode(data).decode("ascii")} for data in raw_inputs
        ]
    except ValueError as error:
        return _fail(str(error), request_id=request_id)

    # 交付血缘：Canvas 用 image.ref，普通 Agent 单图用实际 --input，compose 为空。
    source = derive_source(canvas_ref, specs)

    try:
        data = image_edit_client.edit_image(
            operation=args.operation,
            prompt=args.prompt,
            input_images=input_images,
            request_id=request_id,
            aspect_ratio=aspect_ratio,
            canvas=canvas_payload,
            source=source,
            sync=sync_mode,
        )
    except image_edit_client.ImageEditClientError as error:
        return _fail(
            str(error),
            status_code=error.status_code,
            retryable=False if sync_mode else error.retryable,
            request_id=request_id,
        )

    task_id = str(data.get("task_id") or "").strip()
    if not task_id:
        return _fail("图片编辑接口未返回 task_id", request_id=request_id)

    if sync_mode:
        sync_payload = _sync_submit_payload(task_id, data, args.operation)
        if sync_payload is None:
            return _fail(
                "同步图片编辑接口返回异常响应（非 succeeded 完整结果）",
                status_code=502,
                retryable=False,
                request_id=request_id,
            )
        # 同步成功直接输出单行结果，不写、不清理本地任务状态文件：结果已由服务端
        # 保存；完整信封随 stdout 返回，由宿主工具完成回调/扩展发卡。旧异步与
        # query 保持原流程。
        return _succeed_with_request_id(request_id, sync_payload)

    payload = {
        "task_id": task_id,
        "status": data.get("status", "submitted"),
        "created_at": data.get("created_at", 0),
        "retry_after_ms": data.get("retry_after_ms", 0),
    }
    # 提交成功立刻落一份状态，作为诊断与「显式找回 task_id」的依据。
    # 只记录归属元数据，不表示任务是否已交付；交付判定由宿主按 task_id 查询完成。
    try:
        _write_state(task_id, {
            "task_id": task_id,
            "request_id": request_id,
            "session_id": os.environ.get("LINGXI_SESSION_ID", ""),
            "group_id": os.environ.get("LINGXI_GROUP_ID", ""),
            "created_at": payload["created_at"],
            "operation": args.operation,
            "status": payload["status"],
            "retry_after_ms": payload["retry_after_ms"],
        })
        _prune_expired_state(keep_task_id=task_id)
    except OSError:
        # 状态文件只是恢复加速器；写失败不能让已受理的任务看起来失败。
        _diagnose("写入任务状态文件失败，结果仍可通过 query 获取")
    return _succeed_with_request_id(request_id, payload)


def run_query(args: argparse.Namespace) -> int:
    """查询一次；带 --watch 时在 Python 内循环轮询至终态。"""
    task_id = str(args.task_id or "").strip()
    if not task_id:
        return _fail("--task-id 必填")

    request_id = args.request_id or _new_request_id()
    if not args.watch:
        return _query_once(task_id, request_id)
    return _watch(task_id, request_id)


def _query_once(task_id: str, request_id: str) -> int:
    try:
        data = image_edit_client.query_task(task_id=task_id, request_id=request_id)
    except image_edit_client.ImageEditClientError as error:
        return _fail(str(error), status_code=error.status_code, retryable=error.retryable)
    return _succeed(_query_payload(task_id, data))


def _query_payload(task_id: str, data: dict) -> dict:
    """把任务状态裁剪成稳定的 CLI 输出结构。"""
    payload: dict = {
        "task_id": task_id,
        "status": str(data.get("status") or ""),
    }
    if payload["status"] in _TERMINAL_STATUSES:
        images = data.get("images")
        if isinstance(images, list):
            payload["images"] = [_image_entry(item) for item in images if isinstance(item, dict)]
        if data.get("operation"):
            payload["operation"] = data["operation"]
        if data.get("error"):
            # 服务端已把「受控原因 + 限长脱敏说明」拼成一个字符串，
            # 与 asrtask 同构；CLI 原样转发，不再拆字段裁剪。
            payload["error"] = data["error"]
        return payload
    payload["retry_after_ms"] = data.get("retry_after_ms", 0)
    return payload


def _image_entry(image: dict) -> dict:
    """归一化单张交付图片的字段。"""
    return {
        "url": image.get("url", ""),
        "width": image.get("width", 0),
        "height": image.get("height", 0),
        "format": image.get("format", ""),
        "has_alpha": bool(image.get("has_alpha", False)),
    }


def _watch(task_id: str, request_id: str) -> int:
    """在 Python 内循环短 GET 至终态。

    背景进程不能输出到 stdout（沙箱会限容）：进度全部写状态文件，每轮原子
    覆写一次，间隔完全由服务端 retry_after_ms 决定。

    不可重试错误（404/403/参数错误）必须立刻停止：继续轮询一个已过期或无权
    访问的任务只会拖到 MAX_WATCH_ITERATIONS，让用户等几分钟后拿到一个与真实
    原因无关的「轮询上限」错误。
    """
    last: dict = {}
    consecutive_failures = 0
    started_at = time.monotonic()
    for _ in range(_MAX_WATCH_ITERATIONS):
        if time.monotonic() - started_at > _MAX_WATCH_SECONDS:
            _diagnose("watcher 超出总等待预算，请重新查询")
            return _fail("查询任务超时：任务查询窗口可能已结束", retryable=True)
        try:
            data = image_edit_client.query_task(task_id=task_id, request_id=request_id)
        except image_edit_client.ImageEditClientError as error:
            if _is_terminal_query_error(error):
                _diagnose(f"watcher 遇到不可重试错误：{error}")
                return _fail(
                    "任务查询已结束或不可访问：请确认 task_id 属于当前会话，"
                    "或稍后重新查询；不要重新提交",
                    status_code=error.status_code or 400,
                    retryable=False,
                )
            consecutive_failures += 1
            if consecutive_failures > _MAX_CONSECUTIVE_FAILURES:
                _diagnose(f"watcher 连续失败 {consecutive_failures} 次")
                return _fail("查询任务连续失败，请稍后重新查询", status_code=503, retryable=True)
            # 传输层失败只重试有限次数，避免无休止轮询消耗沙箱资源。
            last = {"task_id": task_id, "status": "unknown", "error": str(error)}
            try:
                _write_state(task_id, last)
            except OSError:
                pass
            time.sleep(_MIN_WAIT_SECONDS)
            continue

        consecutive_failures = 0
        payload = _query_payload(task_id, data)
        try:
            _write_state(task_id, payload)
        except OSError:
            _diagnose("写入任务状态文件失败")
        if payload.get("status") in _TERMINAL_STATUSES:
            return 0
        time.sleep(_interval_to_wait(int(data.get("retry_after_ms") or 0)))

    _diagnose("watcher 达到轮询上限仍未收敛，请重新查询")
    return 1


def _is_terminal_query_error(error: "image_edit_client.ImageEditClientError") -> bool:
    """判断查询错误是否意味着「不该再查」。

    404 = 任务查询窗口结束（1 小时 TTL 到期）或 task_id 不存在；
    403 = 归属不符；401 = 登录态失效；4xx 且 retryable=False = 参数错误。
    这些都不会因为再查一次而变好，必须停止而不是耗尽轮询预算。
    """
    if error.status_code in (401, 403, 404):
        return True
    if not error.retryable and 400 <= error.status_code < 500:
        return True
    return False


def _read_state_payload(task_id: str) -> dict | None:
    """读取一条状态文件；不存在或损坏时返回 None。"""
    try:
        target = _state_dir() / f"{task_id}.json"
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _state_dir() -> Path:
    """状态目录固定在工作区内，Skill 不能传任意路径。"""
    workspace = os.environ.get(_ENV_WORKSPACE_DIR, "").strip()
    if not workspace:
        raise OSError(f"缺少 {_ENV_WORKSPACE_DIR}，无法派生任务状态文件")
    return Path(workspace) / ".lingxi" / "canvas" / "tasks"


def _write_state(task_id: str, payload: dict) -> None:
    """用临时文件 + rename 原子覆写任务状态。

    只有 ``_STATE_VOLATILE_KEYS`` 会被整组覆盖；提交元数据一经写入不再变动。
    过期判断用稳定的 ``created_at`` 而非 ``mtime``——每次覆写都会刷新 mtime。
    """
    if not task_id.isdigit():
        raise OSError(f"task id 非法：{task_id!r}")
    directory = _state_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    merged = dict(_read_state_payload(task_id) or {})
    for key, value in payload.items():
        if key in _STATE_VOLATILE_KEYS:
            continue
        merged[key] = value
    # 易变字段整组覆盖，避免旧错误残留到终态。
    for key in _STATE_VOLATILE_KEYS:
        if key in payload:
            merged[key] = payload[key]
        else:
            merged.pop(key, None)

    target = directory / f"{task_id}.json"
    temporary = directory / f".{task_id}.json.tmp"
    temporary.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, target)


def _prune_expired_state(keep_task_id: str = "") -> None:
    """按提交时间清理过期状态文件。

    没有全量扫描入口，因此把清理挂到每次提交成功之后。``keep_task_id`` 是刚
    写入的任务，必须跳过：服务端 ``created_at`` 与本地时钟可能不同源。
    """
    try:
        directory = _state_dir()
    except OSError:
        return
    if not directory.is_dir():
        return
    now = time.time()
    for entry in directory.iterdir():
        name = entry.name
        if not name.endswith(".json") or name.startswith("."):
            continue
        task_id = name[: -len(".json")]
        if not task_id.isdigit() or task_id == keep_task_id:
            continue
        try:
            payload = _read_state_payload(task_id) or {}
            created_at = payload.get("created_at") or 0
            # created_at 缺失（旧文件）时退回 mtime。
            baseline = float(created_at) if created_at else entry.stat().st_mtime
            if now - baseline > _STATE_TTL_SECONDS:
                entry.unlink(missing_ok=True)
        except OSError:
            continue


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="image-canvas", description="图片 Canvas 编辑 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    submit = sub.add_parser("submit", help="提交图片编辑任务，立即返回 task_id")
    submit.add_argument(
        "--input",
        action="append",
        required=True,
        help="图片引用：file:///abs/path、sandbox:///abs/path 或 https://…，可重复且保序",
    )
    submit.add_argument("--operation", required=True, choices=sorted(_ALLOWED_OPERATIONS))
    submit.add_argument("--prompt", required=True, help="Skill 改写后的用户意图")
    submit.add_argument(
        "--canvas-context",
        help="Canvas 上下文 JSON 文件（file:<path>）；有 Canvas 时传 "
        + "file:$WORKSPACE_DIR/"
        + _CANVAS_CONTEXT_REL_PATH,
    )
    submit.add_argument("--aspect-ratio", help="仅 ratio 使用；Canvas 调用时优先取上下文中的比例")
    submit.add_argument("--request-id", help="可选；缺省时生成 UUID")
    submit.add_argument(
        "--sync",
        action="store_true",
        help="在当前 POST 内同步等待编辑完成并返回图片结果；省略时保持原异步受理协议",
    )
    submit.set_defaults(handler=run_submit)

    query = sub.add_parser("query", help="查询一次任务状态（--watch 为循环轮询）")
    query.add_argument("--task-id", required=True, help="submit 返回的任务号")
    query.add_argument(
        "--watch",
        action="store_true",
        help="在当前进程内轮询至终态；不输出 stdout，只写状态文件",
    )
    query.add_argument("--request-id", help="可选；缺省时生成 UUID")
    query.set_defaults(handler=run_query)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        return _fail("缺少子命令")
    try:
        return handler(args)
    except ValueError as error:
        return _fail(str(error))
    except Exception as error:  # noqa: BLE001 - 未预期异常也必须落成单行 JSON
        _diagnose(f"image-canvas CLI 未预期错误：{type(error).__name__}")
        return _fail("图片编辑调用失败", retryable=False)


if __name__ == "__main__":
    raise SystemExit(main())
