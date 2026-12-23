"""
asr_client.py — 录音文件识别任务式接口（ASR File）客户端。

对接 lingxi-server public-api 的异步任务式转写接口：
    POST /api/public/v1/agent-runtime/asr/tasks          提交，立即返回 task_id
    GET  /api/public/v1/agent-runtime/asr/tasks/:task_id 凭任务号取结果（四态）

提交请求体为 **multipart/form-data**：audio_url / format / audio_duration_ms /
options 为普通表单字段（options 为 JSON 字符串），file 为**文件字段**（原始音频
字节，不做 base64）；Content-Type 与 boundary 由 requests 自动生成。查询为无请求
体的 GET，不带 Content-Type。

说话人场景由 options.speaker_scene 指定，取 SUBMIT_SPEAKER_SCENE（见常量区）；
服务端在未收到 options 时按 long_meeting 处理。

接口契约见仓库根目录《录音文件识别任务式接口（ASR File）.md》：
- 鉴权：登录态（Cookie wps_sid / X-User-Token 等）+ 必填头 X-Cc-Session-ID；
  提交与查询必须使用同一个 X-Cc-Session-ID。
- 另发送 X-Cc-Run-ID（本轮 run 标识，**必填**）、X-Cc-Exec-Env（来源执行环境，
  **必填**）与 X-Client-Type，便于服务端做链路归因与路由。
- 响应信封：成功 {v7code:0, result:"ok", data:{...}}；失败无 data，
  错误判断用 HTTP 状态码 + result，不硬编码 v7code。
- 任务四态：submitted / running / succeeded / failed；failed 是合法业务终态
  （HTTP 仍 200），succeeded 时 text 为空串表示静音/无有效语音，同样是成功。
- 轮询间隔 >= 3s（上游建议 3~5s），客户端总预算 >= 10 分钟；
  服务端创建后 30 分钟未终态归档 failed("task timed out")；任务保留 24h。

环境契约（由 app-server bash/python 执行环境注入，与 lingxi-sandbox 一致）：
- TMP_LX_UUID：wps_sid 登录态（必填，缺失即报错，不回落其它来源）。
- SESSION_ID：当前会话 ID，作为 X-Cc-Session-ID 发送（必填）。
- LINGXI_GROUP_ID：本轮 run 标识，作为 X-Cc-Run-ID 发送（**必填**，缺失即报错）。
- LINGXI_EXEC_ENV：来源执行环境（local / sandbox），作为 X-Cc-Exec-Env 发送
  （**必填**，缺失即报错）。
- CLIENT_TYPE：可选，客户端类型；缺省 lingxi_claw（与 app-server 运行时接口一致）。
- CC_REGION：可选路由 region，非空时附加 ?x_cc_region=<值>。
- ASR_API_BASE：可选，覆盖默认服务 origin（测试/私有部署用）。

ffmpeg 获取（本地音视频预处理用，三选一，均为可选）：
- ASR_FFMPEG_DIR：已装好 ffmpeg/ffprobe 的目录（离线沙箱推荐）；
- ASR_FFMPEG_BIN + ASR_FFPROBE_BIN：两个可执行文件的绝对路径；
- ASR_FFMPEG_URL：平台压缩包地址，覆盖默认下载源。

不设置以上变量时，从 CDN（qn.cache.wpscdn.cn，LGPL 构建）按平台下载压缩包到
本机缓存目录（macOS 为 ~/Library/Caches/lingxi/ffmpeg、Linux 为
~/.cache/lingxi/ffmpeg、Windows 为 %LOCALAPPDATA% 下的 lingxi/ffmpeg）；下载后会
按内置 sha256 校验已登记的包；未登记包不会校验。下载失败或校验失败时回退系统
PATH 中的 ffmpeg/ffprobe。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import shutil
import sys
import time
import urllib.parse
from typing import Any, Optional

import requests

# ── 常量 ──────────────────────────────────────────────────────────────

DEFAULT_BASE_URL = "https://lingxi.wps.cn"
SUBMIT_PATH = "/api/public/v1/agent-runtime/asr/tasks"
DEFAULT_CLIENT_TYPE = "lingxi_claw"  # 与 app-server 运行时接口保持一致（X-Client-Type 缺省值）

POLL_INTERVAL = 3.0          # 轮询间隔（秒）；文档要求不低于 3s，别低于 1s
DEFAULT_TIMEOUT = 600.0      # transcribe 默认总预算（秒），文档要求 >= 10 分钟
QUERY_TIMEOUT = 30           # 单次查询 HTTP 超时（秒），与服务端查询超时一致
SUBMIT_TIMEOUT = 300         # 提交 HTTP 超时（秒）：上传音频并物化可能较慢
MAX_AUDIO_BYTES = 150 * 1024 * 1024  # 音频大小上限 150 MiB
# 轮询时对**可重试**的单次查询失败（网络抖动 / 429 / 5xx）容忍的次数。
# 超过该次数仍失败才放弃——否则一次抖动就会丢掉一个服务端仍在正常跑的任务。
POLL_MAX_TRANSIENT_FAILURES = 3

MAX_DURATION_SECONDS = 5 * 3600     # PRD：录音时长上限 5 小时，超过直接拒绝
CONVERT_TIMEOUT = 1800              # ffmpeg 转码/抽轨超时（秒）
# 转码目标码率上限 64 kbps。原音频码率更低时保持原码率（不升码）：
# 详见 target_audio_bitrate()。
TARGET_AUDIO_BITRATE = 64 * 1000
PROBE_REMOTE_TIMEOUT = 60           # ffprobe 直接读远端 URL 的超时（秒）
PROBE_TIMEOUT = 120                 # 本地文件 ffprobe 探测超时（秒）
TERMINAL_STATUSES = ("succeeded", "failed")

# ffmpeg/ffprobe 的文本输出解码参数。Windows 上 subprocess 默认按本地编码（GBK）
# 解码子进程输出，而 ffmpeg 的 stderr 与媒体元数据里可能含非法 GBK 字节（如 MP3 标签
# 里的 0xAE、中文路径），会在 subprocess 的**读取线程**里抛 UnicodeDecodeError ——
# 该异常不向上冒泡，只导致 stdout 丢失（表现为 JSON 解析失败、时长探测为 null，
# 进而退化成一次不必要的转码），排查成本高。统一强制 UTF-8 + errors="replace"：
# ffprobe 的 JSON 本就是 UTF-8，ffmpeg 的中文报错即使个别字节不可解也只降级为占位符。
_TEXT_OUTPUT = {"encoding": "utf-8", "errors": "replace"}

# 服务端支持的 format 能力集（大小写不敏感、允许前导 "."；ogg-opus 归一为 ogg）。
SUPPORTED_FORMATS = ("mp3", "wav", "m4a", "aac", "amr", "ogg", "spx")

# 提交时随请求发送的 options（multipart 普通字段，值为 JSON 字符串）。
# 服务端契约（public-api 的 options.speaker_scene，取值来自 env 的
# ASRFileSpeakerScene 枚举，当前三个合法值）：
#   "long_meeting"      长会议场景（服务端默认；映射 ssd_version=300）
#   "long_non_meeting"  长非会议（如讲座/自由讨论；当前选用）
#   "short_audio"       短音频（上游建议 ssd_version=200）
# 传入未列出的值会被服务端以 InvalidArgument(400) 拒且不创建任务。
# semantic_smoothing: bool，缺省服务端取 true（语义顺滑）。
# 不传 options 时服务端按自身默认（long_meeting）处理。
SUBMIT_SPEAKER_SCENE = "long_non_meeting"
SUBMIT_SEMANTIC_SMOOTHING: Optional[bool] = None   # None = 不发送该字段，用服务端默认
SUBMIT_OPTIONS: dict[str, Any] = {
    "speaker_scene": SUBMIT_SPEAKER_SCENE,
    **({"semantic_smoothing": SUBMIT_SEMANTIC_SMOOTHING}
       if SUBMIT_SEMANTIC_SMOOTHING is not None else {}),
}

# 视频容器：服务端 format 能力集不含视频，需先抽音轨为 mp3 再提交。
VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv", ".wmv", ".m4v", ".ts", ".mpeg", ".mpg")

# 裸音频（无容器/头信息）：既读不出时长/码率，ffmpeg 也必须显式给 -f/-ar/-ac 才能
# 解码。本 skill 不猜测这些参数（猜错会得到音调错乱、不可用的转写结果），直接拒绝。
# 服务端 format 能力集本身也不含 raw/pcm。
HEADERLESS_EXTENSIONS = (".raw", ".pcm")

# 音频扩展名 → 服务端 format
_EXTENSION_FORMATS = {
    ".mp3": "mp3",
    ".wav": "wav",
    ".wave": "wav",
    ".m4a": "m4a",
    ".aac": "aac",
    ".amr": "amr",
    ".ogg": "ogg",
    ".oga": "ogg",
    ".opus": "ogg",
    ".spx": "spx",
}

# 音频格式 → multipart 文件字段的 Content-Type（服务端以 format 字段为准，此处仅为语义完整）
_FORMAT_MIME = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "amr": "audio/amr",
    "ogg": "audio/ogg",
    "spx": "audio/ogg",
}


class ASRError(Exception):
    """ASR 接口调用失败。

    attributes:
        status_code: HTTP 状态码（网络/本地错误为 0）。
        result: 响应信封的 result 字段（如 InvalidArgument / RateLimiter）。
        hint: 响应信封的 hint 字段或本地错误说明。
        retryable: 是否建议重试（429/5xx/网络错误）。
        task_id: 已创建的任务号（仅提交后的失败/超时才有，便于直接调 query）。
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        result: str = "",
        hint: str = "",
        retryable: bool = False,
        task_id: str = "",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.result = result
        self.hint = hint
        self.retryable = retryable
        self.task_id = task_id


# ── 环境解析 ──────────────────────────────────────────────────────────


def _as_int(value: Any) -> int:
    """尽力把值转为 int（用于 ffprobe 的字符串数字字段）；失败返回 0。"""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def target_audio_bitrate(original_bps: Any = None) -> int:
    """转码目标码率（bps）：min(64 kbps, 原码率)。

    原音频码率更低时保持原码率（不做升码），读不到或非法时用 64 kbps。
    """
    bps = _as_int(original_bps)
    return min(TARGET_AUDIO_BITRATE, bps) if bps > 0 else TARGET_AUDIO_BITRATE


def _resolve_sid() -> str:
    sid = os.environ.get("TMP_LX_UUID", "").strip()
    if not sid:
        raise ASRError(
            "缺少登录态：环境变量 TMP_LX_UUID 未设置（app-server 会在会话登录后注入）",
            hint="请确认当前会话已登录 WPS 账号后重试",
        )
    return sid


def _resolve_session_id() -> str:
    session_id = os.environ.get("SESSION_ID", "").strip()
    if not session_id:
        raise ASRError(
            "缺少会话标识：环境变量 SESSION_ID 未设置",
            hint="X-Cc-Session-ID 为必填头，提交与查询必须使用同一个值",
        )
    return session_id


def _resolve_run_id() -> str:
    """本轮 run 标识（即 X-Cc-Run-ID 取值），来自环境变量 LINGXI_GROUP_ID。

    LINGXI_GROUP_ID 由宿主注入（app-server 走 runmeta.BillingEnv，sandbox 走对等
    实现，与 LINGXI_SESSION_ID 成组出现）。该头为**必填**：缺失即报错，宁可失败
    也不发出一个无法归因的请求。
    """
    run_id = os.environ.get("LINGXI_GROUP_ID", "").strip()
    if not run_id:
        raise ASRError(
            "缺少轮次标识：环境变量 LINGXI_GROUP_ID 未设置",
            hint="X-Cc-Run-ID 为必填头（本轮 run 标识），请确认宿主已注入 LINGXI_GROUP_ID 后重试",
        )
    return run_id


def _resolve_exec_env() -> str:
    """来源执行环境（即 X-Cc-Exec-Env 取值），来自环境变量 LINGXI_EXEC_ENV。

    取值与平台词表一致（app-server 为 local，sandbox 为 sandbox），与
    LINGXI_SESSION_ID / LINGXI_GROUP_ID 成组注入。该头为**必填**：缺失即报错。
    """
    exec_env = os.environ.get("LINGXI_EXEC_ENV", "").strip()
    if not exec_env:
        raise ASRError(
            "缺少执行环境标识：环境变量 LINGXI_EXEC_ENV 未设置",
            hint="X-Cc-Exec-Env 为必填头（来源执行环境），请确认宿主已注入 LINGXI_EXEC_ENV 后重试",
        )
    return exec_env


def _resolve_client_type() -> str:
    """客户端类型（即 X-Client-Type 取值）。

    缺省 lingxi_claw，与 app-server 运行时接口（context_manager / serverapi）
    的硬编码行为一致；CLIENT_TYPE 非空时以环境注入为准。
    """
    return os.environ.get("CLIENT_TYPE", "").strip() or DEFAULT_CLIENT_TYPE


def _resolve_base_url() -> str:
    base = (os.environ.get("ASR_API_BASE") or DEFAULT_BASE_URL).strip().rstrip("/")
    return base


def _build_url(path: str) -> str:
    """拼接 origin + path，并在 CC_REGION 非空时附加 x_cc_region 路由参数。"""
    url = _resolve_base_url() + path
    region = os.environ.get("CC_REGION", "").strip()
    if region:
        separator = "&" if "?" in url else "?"
        url += f"{separator}x_cc_region={urllib.parse.quote(region)}"
    return url


def _headers() -> dict[str, str]:
    """公共请求头：会话 / 轮次 / 执行环境 / 客户端类型。

    提交体为 multipart/form-data，Content-Type（含 boundary）交给 requests 生成；
    这里不能预设 Content-Type: application/json，否则会覆盖掉 multipart 的 boundary。
    """
    headers = {
        "X-Cc-Session-ID": _resolve_session_id(),
        "X-Cc-Run-ID": _resolve_run_id(),
        "X-Cc-Exec-Env": _resolve_exec_env(),
        "X-Client-Type": _resolve_client_type(),
    }
    return headers


def _cookies() -> dict[str, str]:
    return {"wps_sid": _resolve_sid()}


# ── 信封解析 ──────────────────────────────────────────────────────────


def _unwrap_envelope(response: requests.Response) -> dict[str, Any]:
    """解析 {v7code, result, data} 信封；非 200 / 非 ok 抛 ASRError。"""
    status = response.status_code
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise ASRError(
            f"ASR 接口返回了无法解析的响应（HTTP {status}）",
            status_code=status,
            retryable=status >= 500,
        )
    result = str(payload.get("result") or "")
    if status == 200 and result == "ok":
        data = payload.get("data")
        return data if isinstance(data, dict) else {}
    hint = str(payload.get("hint") or payload.get("msg") or "")
    raise ASRError(
        f"ASR 接口调用失败：HTTP {status} result={result or 'unknown'}"
        + (f" hint={hint}" if hint else ""),
        status_code=status,
        result=result,
        hint=hint,
        # 429 限流与 5xx（灵犀基础设施 / 上游网关）可退避重试；4xx 参数类不重试。
        retryable=status == 429 or status >= 500,
    )


# ── 提交 / 查询 ────────────────────────────────────────────────────────


def _form_field(value: Any) -> tuple[None, str]:
    """构造 requests 的普通表单字段：以 (None, 值) 编码为无文件名的 form-data part。"""
    return (None, str(value))


def _audio_file_part(filename: str, data: bytes, fmt: str) -> tuple[str, bytes, str]:
    """构造 audio 文件字段 `file`：(文件名, 原始字节, Content-Type)。

    以 (文件名, 字节, ...) 形式传给 requests，会编码为带 filename 的**文件 part**
    （而非 base64 普通字段）；Content-Type 按音频格式推断，未知格式回落 octet-stream。
    """
    return (filename, data, _FORMAT_MIME.get(fmt, "application/octet-stream"))


def normalize_duration_ms(value: Any) -> Optional[int]:
    """把音频时长归一为**毫秒正整数**；未知/非正/非法值一律返回 None。

    返回 None 表示调用方无法确定时长（如流式/无头容器），此时调用方不得提交，
    而应先转码后重读（见 prepare_audio）。
    """
    if value is None or value == "":
        return None
    try:
        ms = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return ms if ms > 0 else None


def submit_task(
    *,
    audio_path: Optional[str] = None,
    audio_url: Optional[str] = None,
    audio_base64: Optional[str] = None,
    format: str = "",
    audio_duration_ms: Optional[int] = None,
) -> dict[str, Any]:
    """提交转写任务，返回 data（含 task_id / status / created_at）。

    audio_path / audio_url / audio_base64 三选一：
      - audio_url：公网可访问的 http(s) 地址，直接透传；
      - audio_path：本地文件（<= 150 MiB），以 multipart 文件字段 file 提交原始字节；
      - audio_base64：调用方已 base64 编码的内容（本地解码后同样以文件字段提交）。
    format 缺省时按 audio_path 扩展名推断。
    audio_duration_ms 为**必填**（服务端要求）：音频时长（**毫秒**）。读不出时
    长的格式需先转码为 m4a 再读（见 prepare_audio），不得猜测或发 0。

    请求体为 **multipart/form-data**：audio_url / format / audio_duration_ms /
    options 为普通表单字段，file 为**文件字段**（原始音频字节，不做 base64）；
    Content-Type 与 boundary 由 requests 自动生成。
    options 取 SUBMIT_OPTIONS（当前 speaker_scene=long_non_meeting），服务端据此
    选说话人场景；不传时服务端用自己的默认值。
    """
    sources = [s for s in (audio_path, audio_url, audio_base64) if s]
    if len(sources) != 1:
        raise ASRError("audio_path / audio_url / audio_base64 必须且只能提供一个")

    audio_url_field: Optional[str] = None
    raw = b""
    filename = ""
    fmt = format
    if audio_url:
        parsed = urllib.parse.urlparse(audio_url)
        if parsed.scheme not in ("http", "https"):
            raise ASRError(f"audio_url 必须是 http(s) 地址：{audio_url}")
        audio_url_field = audio_url
        fmt = format or _guess_format_from_name(audio_url)
    elif audio_path:
        raw = _read_local_audio(audio_path)
        filename = os.path.basename(audio_path)
        fmt = format or _guess_format_from_name(audio_path)
    else:
        raw = _decode_audio_base64(audio_base64 or "")
        fmt = format
    if not fmt:
        raise ASRError(
            "无法推断音频格式，请显式传 --format",
            hint=f"支持：{', '.join(SUPPORTED_FORMATS)}",
        )
    fmt = normalize_format(fmt)

    parts: dict[str, Any] = {"format": _form_field(fmt)}
    if audio_url_field is not None:
        parts["audio_url"] = _form_field(audio_url_field)
    else:
        parts["file"] = _audio_file_part(filename or f"audio.{fmt}", raw, fmt)
    duration_ms = normalize_duration_ms(audio_duration_ms)
    if duration_ms is None:
        raise ASRError(
            "缺少音频时长：audio_duration_ms 为必填表单字段",
            hint=(
                "本地文件应先经 prepare_audio 探测时长（读不出会自动转 m4a 后再读）；"
                "audio_url 提交可用 probe_remote_duration 探测"
            ),
        )
    parts["audio_duration_ms"] = _form_field(duration_ms)
    if SUBMIT_OPTIONS:
        parts["options"] = _form_field(
            json.dumps(SUBMIT_OPTIONS, ensure_ascii=False, separators=(",", ":"))
        )

    response = _request(
        "post", SUBMIT_PATH, files=parts, timeout=SUBMIT_TIMEOUT
    )
    return _unwrap_envelope(response)


def _request(method: str, path: str, **kwargs: Any) -> requests.Response:
    """发请求，把 requests 的网络层异常包成**可重试**的 ASRError。

    requests.ConnectionError / ReadTimeout / ProxyError 等是典型应重试的情况，
    但它们不是 ASRError；若不包装，会落到 CLI 的兵底分支被当成不可重试。
    """
    try:
        return getattr(requests, method)(
            _build_url(path), headers=_headers(), cookies=_cookies(), **kwargs
        )
    except requests.RequestException as exc:
        raise ASRError(
            f"请求失败（网络异常）：{type(exc).__name__}: {exc}",
            hint="网络抖动/代理异常属可重试；可稍后重试，或确认代理与服务地址可达",
            retryable=True,
        ) from exc


def query_task(task_id: str) -> dict[str, Any]:
    """查询任务状态，返回 data（task_id / status / created_at / text /
    duration_seconds，failed 时另有 error）。"""
    task_id = (task_id or "").strip()
    if not task_id:
        raise ASRError("task_id 不能为空")
    path = f"{SUBMIT_PATH}/{urllib.parse.quote(task_id)}"
    response = _request("get", path, timeout=QUERY_TIMEOUT)
    return _unwrap_envelope(response)


def wait_for_task(
    task_id: str,
    *,
    poll_interval: float = POLL_INTERVAL,
    timeout: float = DEFAULT_TIMEOUT,
    on_progress: Optional[Any] = None,
) -> dict[str, Any]:
    """轮询**已有**任务到终态，返回最终 data。

    ``transcribe`` 与 ``query`` 共用这一套等待语义：**默认等到终态**，只有显式
    不等待时才提前返回——两条命令的等待行为由此保持完全一致。
    failed 是合法业务终态（正常返回），不抛异常，由调用方检查 status。
    超过 timeout 仍未终态时抛 ASRError（服务端任务仍在跑，error.task_id 已填好）。
    轮询期间对可重试的单次查询失败容忍 POLL_MAX_TRANSIENT_FAILURES 次。
    on_progress(status, remaining_seconds) 每次轮询后回调（可选）。
    """
    task_id = (task_id or "").strip()
    if not task_id:
        raise ASRError("task_id 不能为空")

    deadline = time.monotonic() + max(timeout, poll_interval)
    interval = max(poll_interval, POLL_INTERVAL)
    transient_failures = 0
    while True:
        try:
            data = query_task(task_id)
            transient_failures = 0
        except ASRError as exc:
            # 只容忍可重试的失败（网络 / 429 / 5xx）；4xx 等硬错误立即上报。
            if not exc.retryable or transient_failures >= POLL_MAX_TRANSIENT_FAILURES:
                exc.task_id = exc.task_id or task_id
                raise
            transient_failures += 1
            if on_progress:
                on_progress(
                    f"retry({transient_failures}/{POLL_MAX_TRANSIENT_FAILURES})",
                    max(0.0, deadline - time.monotonic()),
                )
            if time.monotonic() >= deadline:
                break
            time.sleep(interval)
            continue
        status = str(data.get("status") or "")
        if on_progress:
            on_progress(status, max(0.0, deadline - time.monotonic()))
        if status in TERMINAL_STATUSES:
            return data
        if time.monotonic() >= deadline:
            break
        time.sleep(interval)

    raise ASRError(
        f"任务 {task_id} 在 {timeout:.0f}s 内未到达终态",
        hint="服务端任务保留 24h，可稍后用 task_id 调 query 继续取结果",
        retryable=True,
        task_id=task_id,
    )


def transcribe(
    *,
    audio_path: Optional[str] = None,
    audio_url: Optional[str] = None,
    audio_base64: Optional[str] = None,
    format: str = "",
    audio_duration_ms: Optional[int] = None,
    poll_interval: float = POLL_INTERVAL,
    timeout: float = DEFAULT_TIMEOUT,
    on_progress: Optional[Any] = None,
    on_submitted: Optional[Any] = None,
    wait: bool = True,
) -> dict[str, Any]:
    """提交并（默认）轮询到终态，返回最终 data。

    failed 是合法业务终态：不抛异常，由调用方检查 status。
    超过 timeout 仍未终态时抛 ASRError（本地超时，服务端任务仍在跑；
    error.task_id 已填好，调用方无需从文案里抠任务号）。
    轮询期间对可重试的单次查询失败容忍 POLL_MAX_TRANSIENT_FAILURES 次。
    on_progress(status, remaining_seconds) 每次轮询后回调（可选）。
    on_submitted(task_id) 提交成功后**立即**回调（早于轮询）：即使后续
    进程因宿主超时被杀，调用方也已能拿到任务号去 query。
    wait=False 时提交后立即返回（status=submitted），不轮询、不阻塞。
    audio_duration_ms 同 submit_task：**必填**（给不出时长时应先转码/探测）。
    """
    submitted = submit_task(
        audio_path=audio_path,
        audio_url=audio_url,
        audio_base64=audio_base64,
        format=format,
        audio_duration_ms=audio_duration_ms,
    )
    task_id = str(submitted.get("task_id") or "")
    if not task_id:
        raise ASRError(f"提交成功但未返回 task_id：{submitted!r}")
    if on_submitted:
        on_submitted(task_id)
    if not wait:
        return submitted
    # 与 query 共用同一套等待语义（见 wait_for_task），避免两条命令行为漂移。
    return wait_for_task(
        task_id,
        poll_interval=poll_interval,
        timeout=timeout,
        on_progress=on_progress,
    )


# ── 本地文件与格式处理 ─────────────────────────────────────────────────


def _read_local_audio(path: str) -> bytes:
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        raise ASRError(f"读取本地音频失败：{path}（{exc}）") from exc
    if not raw:
        raise ASRError(f"音频文件为空：{path}")
    if len(raw) > MAX_AUDIO_BYTES:
        raise ASRError(
            f"音频超过 {MAX_AUDIO_BYTES // (1024 * 1024)} MiB 上限：{len(raw)} bytes",
            hint="请先裁剪/压缩音频，或改用公网 audio_url 提交",
        )
    return raw


def _decode_audio_base64(value: str) -> bytes:
    """把调用方传入的 base64 音频解码为原始字节（提交时仍以文件字段上传）。"""
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, TypeError) as exc:  # binascii.Error 是 ValueError 的子类
        raise ASRError(f"audio_base64 不是合法的 base64 编码：{exc}") from exc
    if not raw:
        raise ASRError("audio_base64 解码后为空")
    if len(raw) > MAX_AUDIO_BYTES:
        raise ASRError(
            f"音频超过 {MAX_AUDIO_BYTES // (1024 * 1024)} MiB 上限：{len(raw)} bytes",
            hint="请先裁剪/压缩音频，或改用公网 audio_url 提交",
        )
    return raw


def normalize_format(value: str) -> str:
    """归一 format：去前导点、小写、ogg-opus → ogg；非法值抛 ASRError。"""
    fmt = (value or "").strip().lower().lstrip(".")
    if fmt == "ogg-opus":
        fmt = "ogg"
    if fmt not in SUPPORTED_FORMATS:
        raise ASRError(
            f"不支持的音频格式：{value!r}",
            hint=f"支持：{', '.join(SUPPORTED_FORMATS)}（ogg-opus 为 ogg 别名）",
        )
    return fmt


def _guess_format_from_name(name: str) -> str:
    """按文件名/URL 路径扩展名推断 format；推断不出返回空串。"""
    path = urllib.parse.urlparse(name).path if "://" in name else name
    ext = os.path.splitext(path)[1].lower()
    if ext == ".opus":
        return "ogg"
    return _EXTENSION_FORMATS.get(ext, "")


def is_video_path(path: str) -> bool:
    """判断本地路径是否为视频容器（需先抽音轨）。"""
    return os.path.splitext(path)[1].lower() in VIDEO_EXTENSIONS


# ── ffmpeg / ffprobe（默认从 CDN 下载到本机缓存）────────────────

# 下载/复用配置：默认走 CDN，也可直接复用已装好的二进制。
FFMPEG_ENV_DIR = "ASR_FFMPEG_DIR"      # 含 ffmpeg/ffprobe 的目录
FFMPEG_ENV_BIN = "ASR_FFMPEG_BIN"      # ffmpeg 可执行文件路径
FFMPEG_ENV_PROBE = "ASR_FFPROBE_BIN"   # ffprobe 可执行文件路径
FFMPEG_ENV_URL = "ASR_FFMPEG_URL"      # 覆盖默认下载地址（整包 URL）

# 默认下载源（LGPL 构建）。**必须 https**：下载的是会被直接执行的二进制，
# 明文 HTTP 等于把本地执行权交给链路上的任何人。压缩包内容为
# <任意目录>/{ffmpeg,ffprobe}；darwin.zip 是 x86_64+arm64 universal，一份同时
# 覆盖 Intel 与 Apple Silicon。解压时按文件名定位二进制，不依赖内层目录名
# （各平台/架构命名不统一：darwin / darwin-arm64 / ohos / win32 …）。
#
# 当前路径使用构建日期版本段（20261120）；由于 CDN 是不可变缓存（max-age=1y），
# 覆盖同名文件无法可靠刷新；每次重建产物就换一个版本目录，旧版本继续可用，回滚
# 只需改回上一段的路径。升级时此处与 FFMPEG_PACKAGE_SHA256 必须同一次提交更新。
FFMPEG_CDN_BASE = (
    "https://qn.cache.wpscdn.cn/lingxi-app/copilot-cdn/resource/ffmpeg/20261120"
)
FFMPEG_CDN_FILES = {
    "darwin": "darwin.zip",
    "linux": "linux.zip",
    "win32": "win32.zip",
    "ohos": "ohos.zip",
}
# 已登记平台包的 sha256（与 tools/buildffmpeg/dist/SHA256SUMS.txt 保持一致）。
# 下载后校验，防止链路上被篡改（校验失败则不安装、不回写 crumb）。
# 重新构建并上传包后，这里必须同步更新。
FFMPEG_PACKAGE_SHA256 = {
    "darwin.zip": "aa30ae87e8bc5dd78b194c4a72eb0b2aa6e4fd0ecb436faf0edf1fc0538917d0",
    "linux.zip": "4c1ac2493c0b1699e84f9c743738725c47a1ed48b56f50d4a0215f7e1d579d71",
    "win32.zip": "9942d446c145ab0989ba7b82a397490a464c2911d6c1578feeb1f8d1c60abfad",
    "ohos.zip": "d7ef6f293dda15f54d7b89416509f989a320eb0f11f561f8e8d1e934d06f82f7",
}
FFMPEG_DOWNLOAD_TIMEOUT = 300.0  # 单个平台包（最大 ~114MB）的下载超时（秒）
FFMPEG_INSTALL_CRUMB = "installed.crumb"   # 安装完成标记（内容为来源 URL）
FFMPEG_CACHE_SUBDIR = ("lingxi", "ffmpeg")  # 缓存根目录下的子路径

_FFTOOLS: Optional[tuple[str, str]] = None
_FFTOOLS_SOURCE = ""   # 上一处 ffmpeg 的来源：env / cache / downloaded / system


def _exe_names() -> tuple[str, str]:
    """当前平台下 ffmpeg/ffprobe 的文件名（Windows 带 .exe）。"""
    if sys.platform == "win32":
        return ("ffmpeg.exe", "ffprobe.exe")
    return ("ffmpeg", "ffprobe")


def _arch_token() -> str:
    """归一化 CPU 架构名（arm64 / x86_64 / 其它原样小写）。"""
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if machine in ("x86_64", "amd64", "x64"):
        return "x86_64"
    return machine or "unknown"


def _ffmpeg_cache_dir() -> str:
    """我们自己的 ffmpeg 缓存目录（按平台+架构分目录）。

    刻意不复用任何第三方包的安装目录：那些目录名随依赖版本变化（如新版按「平台+
    架构」取 `bin/darwin_arm64` 等），自管缓存才能与依赖解耦。
    """
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA", "").strip() or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Caches")
    else:
        base = os.environ.get("XDG_CACHE_HOME", "").strip() or os.path.join(
            os.path.expanduser("~"), ".cache"
        )
    return os.path.join(base, *FFMPEG_CACHE_SUBDIR, f"{sys.platform}_{_arch_token()}")


def _resolve_fftools_from_env() -> Optional[tuple[str, str]]:
    """从环境变量解析已装好的 ffmpeg/ffprobe（完全不联网）。

    ASR_FFMPEG_DIR 与 ASR_FFMPEG_BIN/ASR_FFPROBE_BIN 可混用（单独给出其一即可）；
    未配置时返回 None。配置不完整或不可执行时直接报错，宁可不启动也不静默回退
    到慢速下载。
    """
    ffmpeg = os.environ.get(FFMPEG_ENV_BIN, "").strip()
    ffprobe = os.environ.get(FFMPEG_ENV_PROBE, "").strip()
    directory = os.environ.get(FFMPEG_ENV_DIR, "").strip()
    if directory:
        names = _exe_names()
        ffmpeg = ffmpeg or os.path.join(directory, names[0])
        ffprobe = ffprobe or os.path.join(directory, names[1])
    if not ffmpeg and not ffprobe:
        return None
    if not (ffmpeg and ffprobe):
        raise ASRError(
            f"{FFMPEG_ENV_DIR} 与 {FFMPEG_ENV_BIN}/{FFMPEG_ENV_PROBE} 需成对提供 ffmpeg 与 ffprobe",
            hint="只配置其中一个无法工作；请同时给出 ffmpeg 与 ffprobe 的路径，或改为只设目录",
        )
    for name, path in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)):
        if not os.path.isfile(path) or not os.access(path, os.X_OK):
            raise ASRError(
                f"{name} 不可执行：{path}",
                hint="请检查路径是否正确、文件是否带可执行权限（chmod +x）",
            )
    return (ffmpeg, ffprobe)


def _platform_key() -> str:
    """归一平台键：OHOS / OpenHarmony / HarmonyOS 统一为 ``ohos``。

    不能只看 sys.platform：部分鸿蒙运行时报告为 linux，需要靠 platform.system()
    兜底识别。
    """
    if sys.platform in ("ohos", "openharmony"):
        return "ohos"
    if platform.system().strip().lower() in ("ohos", "openharmony", "harmonyos"):
        return "ohos"
    return sys.platform


def _cdn_package() -> str:
    """当前平台应从 CDN 取的包名；无可用包时返回空串。

    鸿蒙（含鸿蒙 PC）当前均为 ARM 架构，ohos.zip 一份覆盖。CDN 的 linux/win32
    包是 x86_64 构建，ARM 上不取用；darwin 为 universal，两种 Mac 架构都可用。
    """
    key = _platform_key()
    name = FFMPEG_CDN_FILES.get(key, "")
    if not name:
        return ""
    if key not in ("darwin", "ohos") and _arch_token() == "arm64":
        return ""
    return name


def _resolve_ffmpeg_url() -> str:
    """当前平台应使用的压缩包地址：ASR_FFMPEG_URL 优先，否则用 CDN 默认值。

    返回空串表示当前平台无可用 CDN 包（未知平台/架构），交由其它来源处理。
    显式配置了非法协议时直接报错，不静默忽略。
    """
    override = os.environ.get(FFMPEG_ENV_URL, "").strip()
    if override:
        if not override.startswith(("http://", "https://")):
            raise ASRError(
                f"{FFMPEG_ENV_URL} 必须是 http(s) 地址：{override!r}",
                hint="请填写平台压缩包的完整下载地址（内含 ffmpeg 与 ffprobe）",
            )
        return override
    name = _cdn_package()
    return f"{FFMPEG_CDN_BASE}/{name}" if name else ""


def _extract_ffmpeg_zip(zip_path: str, dest_dir: str) -> Optional[tuple[str, str]]:
    """把 zip 里的 ffmpeg/ffprobe 解到 dest_dir，返回两个路径（缺失时返回 None）。

    按**文件名**定位，不依赖内层目录名——压缩包内层目录名在各平台/架构间并不
    统一（darwin / darwin-arm64 / win32 …），zip 解压也不保留可执行位，故解出后
    显式 chmod。
    """
    import zipfile

    names = _exe_names()
    os.makedirs(dest_dir, exist_ok=True)
    found: dict[str, str] = {}
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            base = os.path.basename(member.filename)
            if member.is_dir() or base not in names or base in found:
                continue
            target = os.path.join(dest_dir, base)
            with archive.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            found[base] = target
    if len(found) != len(names):
        return None
    for path in found.values():
        os.chmod(path, 0o755)
    return (found[names[0]], found[names[1]])


def _cached_fftools() -> Optional[tuple[str, str]]:
    """本地缓存里已装好的 ffmpeg/ffprobe（标记文件与两个可执行文件都在才算命中）。"""
    exe_dir = _ffmpeg_cache_dir()
    if not os.path.exists(os.path.join(exe_dir, FFMPEG_INSTALL_CRUMB)):
        return None
    paths = tuple(os.path.join(exe_dir, name) for name in _exe_names())
    for path in paths:
        if not os.path.isfile(path):
            return None
        if sys.platform != "win32" and not os.access(path, os.X_OK):
            return None
    return (paths[0], paths[1])


def _sha256_file(path: str) -> str:
    """计算文件 sha256（分块读，避免 100MB+ 包整份进内存）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_ffmpeg_zip(zip_path: str, url: str) -> None:
    """校验收到的压缩包与预期 sha256 一致；不一致则报错（不安装）。

    仅在**未覆盖下载地址**时校验：ASR_FFMPEG_URL 指向用户自选源时，其内容
    不可能匹配内置哈希，此时跳过（由用户自行承担来源可信性）。
    """
    if os.environ.get(FFMPEG_ENV_URL, "").strip():
        return
    name = os.path.basename(urllib.parse.urlparse(url).path)
    expected = FFMPEG_PACKAGE_SHA256.get(name)
    if not expected:
        # 新平台/新包名未登记哈希时暂不阻断；发布前应补齐哈希。
        return
    actual = _sha256_file(zip_path)
    if actual != expected:
        raise ASRError(
            f"ffmpeg 压缩包校验失败：{name}",
            hint=(
                f"期望 sha256={expected}，实际={actual}；可能存在链路篡改或 CDN 内容"
                "与本地构建不一致。请重新构建并上传后同步更新 "
                "FFMPEG_PACKAGE_SHA256"
            ),
        )


def _download_ffmpeg_from_cdn(on_event: Optional[Any] = None) -> Optional[tuple[str, str]]:
    """从 CDN 下载并解压到本地缓存；返回两个路径，失败返回 None。

    只用 requests + zipfile 自己实现（不引入任何第三方 ffmpeg 下载库）：CDN 内容
    由我们自己维护，故把平台判定、缓存位置、解压规则全握在自己手里——上游库的
    平台键名、安装目录名、下载地址都会随版本变化，依赖它容易在升级后静默失效。

    过程中通过 on_event 汇报**两条**事件：下载开始、下载成功/失败（**不报进度**）。
    失败时**不写**标记文件，下次调用会重新尝试。
    """
    url = _resolve_ffmpeg_url()
    if not url:
        return None

    def emit(payload: dict[str, Any]) -> None:
        if on_event:
            on_event(payload)

    import tempfile

    exe_dir = _ffmpeg_cache_dir()
    started = time.monotonic()
    emit({"event": "ffmpeg_download", "status": "start", "url": url})
    try:
        os.makedirs(exe_dir, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="asr-ffmpeg-") as tmp:
            zip_path = os.path.join(tmp, "platform.zip")
            with requests.get(url, stream=True, timeout=FFMPEG_DOWNLOAD_TIMEOUT) as resp:
                resp.raise_for_status()
                with open(zip_path, "wb") as dst:
                    for chunk in resp.iter_content(chunk_size=256 * 1024):
                        dst.write(chunk)
            # 先校完整性，再解压/安装：校验不过就不落盘到缓存目录
            _verify_ffmpeg_zip(zip_path, url)
            tools = _extract_ffmpeg_zip(zip_path, exe_dir)
            if tools is None:
                raise ASRError("压缩包内未找到 ffmpeg/ffprobe（结构与预期不符）")
        with open(
            os.path.join(exe_dir, FFMPEG_INSTALL_CRUMB), "w", encoding="utf-8"
        ) as crumb:
            crumb.write(f"downloaded from {url}\n")
    except Exception as exc:  # noqa: BLE001 — 网络/解压任何失败都转其它来源
        emit({
            "event": "ffmpeg_download",
            "status": "failed",
            "url": url,
            "reason": f"{type(exc).__name__}: {exc}"[:300],
        })
        return None
    emit({
        "event": "ffmpeg_download",
        "status": "ok",
        "url": url,
        "dir": exe_dir,
        "seconds": round(time.monotonic() - started, 1),
    })
    return tools


def _system_fftools() -> Optional[tuple[str, str]]:
    """系统 PATH 中的 ffmpeg/ffprobe（两者都能找到时才返回）。"""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if ffmpeg and ffprobe:
        return (ffmpeg, ffprobe)
    return None


def resolve_ffmpeg(on_event: Optional[Any] = None) -> tuple[str, str, str]:
    """确保 ffmpeg/ffprobe 可用，返回 (ffmpeg, ffprobe, source)。

    source 取值：
      - ``env``       显式配置（ASR_FFMPEG_DIR / ASR_FFMPEG_BIN+ASR_FFPROBE_BIN）
      - ``cache``     本地缓存命中（见 _ffmpeg_cache_dir）
      - ``downloaded``本次从 CDN 下载
      - ``system``    系统 PATH 渠道

    解析顺序：
      1. 显式配置——不联网；
      2. 本地缓存；
      3. 从 CDN 下载并解压进本地缓存（可用 ASR_FFMPEG_URL 覆盖地址）；
      4. 系统 PATH 中的 ffmpeg/ffprobe。

    第 3 步会通过 on_event 汇报「下载开始」与「下载成功/失败」两条事件（不报进度），
    便于调用方把下载过程展示给用户/模型。
    """
    global _FFTOOLS, _FFTOOLS_SOURCE
    if _FFTOOLS is not None:
        return (_FFTOOLS[0], _FFTOOLS[1], _FFTOOLS_SOURCE or "cache")

    explicit = _resolve_fftools_from_env()
    if explicit is not None:
        _FFTOOLS, _FFTOOLS_SOURCE = explicit, "env"
        return (_FFTOOLS[0], _FFTOOLS[1], _FFTOOLS_SOURCE)

    cached = _cached_fftools()
    if cached is not None:
        _FFTOOLS, _FFTOOLS_SOURCE = cached, "cache"
        return (_FFTOOLS[0], _FFTOOLS[1], _FFTOOLS_SOURCE)

    downloaded = _download_ffmpeg_from_cdn(on_event=on_event)
    if downloaded is not None:
        _FFTOOLS, _FFTOOLS_SOURCE = downloaded, "downloaded"
        return (_FFTOOLS[0], _FFTOOLS[1], _FFTOOLS_SOURCE)

    fallback = _system_fftools()
    if fallback is not None:
        _FFTOOLS, _FFTOOLS_SOURCE = fallback, "system"
        return (_FFTOOLS[0], _FFTOOLS[1], _FFTOOLS_SOURCE)

    raise ASRError(
        f"无法获取 ffmpeg/ffprobe：CDN（{FFMPEG_CDN_BASE}/）下载失败，系统 PATH 中也没有",
        hint=(
            f"可用 {FFMPEG_ENV_URL} 换源，或用 {FFMPEG_ENV_DIR}（或 "
            f"{FFMPEG_ENV_BIN}+{FFMPEG_ENV_PROBE}）指向已装好的 ffmpeg；"
            "离线沙箱请预热镜像，或在宿主安装 ffmpeg 后重试"
        ),
    )


def _fftools(on_event: Optional[Any] = None) -> tuple[str, str]:
    """返回 (ffmpeg, ffprobe) 可执行文件路径；不可用时抛中文 ASRError。

    只是 resolve_ffmpeg 的薄封装（丢弃 source）；解析顺序见其文档。
    """
    ffmpeg, ffprobe, _source = resolve_ffmpeg(on_event=on_event)
    return (ffmpeg, ffprobe)


def probe_media(path: str) -> dict[str, Any]:
    """ffprobe 探测媒体：返回 {duration_seconds, bit_rate, audio_tracks:[...]}。

    audio_tracks 每项：{index, codec, channels, channel_layout, language, bit_rate}，
    index 为 ffmpeg 流序号（供 -map 0:a:<n> / --audio-track 使用）。
    bit_rate 为容器整体码率（bps，读不到为 0）。
    """
    import subprocess

    _, ffprobe = _fftools()
    command = [
        ffprobe, "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", path,
    ]
    try:
        proc = subprocess.run(command, capture_output=True, timeout=PROBE_TIMEOUT, **_TEXT_OUTPUT)
    except OSError as exc:
        raise ASRError(f"ffprobe 执行失败：{path}（{exc}）") from exc
    except subprocess.SubprocessError as exc:
        # 超时不能让它以 TimeoutExpired 这种英文异常名冒到 CLI，破坏中文错误契约
        raise ASRError(
            f"ffprobe 探测超时：{path}",
            hint=f"单次探测上限 {PROBE_TIMEOUT} 秒；请确认文件未损坏、或改用支持流式读取的容器后重试",
        ) from exc
    if proc.returncode != 0:
        raise ASRError(f"ffprobe 无法解析媒体文件：{path}", hint=(proc.stderr or "").strip()[:500])
    try:
        info = json.loads(proc.stdout or "{}")
    except ValueError as exc:
        raise ASRError(f"ffprobe 输出无法解析：{path}（{exc}）") from exc

    duration = 0.0
    fmt = info.get("format") or {}
    try:
        duration = float(fmt.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0

    tracks: list[dict[str, Any]] = []
    for stream in info.get("streams") or []:
        if stream.get("codec_type") != "audio":
            continue
        if duration <= 0.0:
            try:
                duration = float(stream.get("duration") or 0.0)
            except (TypeError, ValueError):
                pass
        tags = stream.get("tags") or {}
        tracks.append({
            "index": int(stream.get("index", 0)),
            "codec": str(stream.get("codec_name") or "unknown"),
            "channels": int(stream.get("channels") or 0),
            "channel_layout": str(stream.get("channel_layout") or ""),
            "language": str(tags.get("language") or ""),
            "bit_rate": _as_int(stream.get("bit_rate")),
        })
    return {
        "duration_seconds": duration,
        "bit_rate": _as_int(fmt.get("bit_rate")),
        "audio_tracks": tracks,
    }


def probe_duration(path: str) -> Optional[float]:
    """轻量读取音频时长（秒）：优先 mutagen（纯 Python），失败回落 ffprobe。

    读不出返回 None（如无头/流式容器）。
    """
    try:
        import mutagen

        audio = mutagen.File(path)
        if audio is not None and audio.info is not None:
            length = float(getattr(audio.info, "length", 0.0) or 0.0)
            if length > 0:
                return length
    except Exception:  # noqa: BLE001 — mutagen 对个别容器抛各类异常，统一回落
        pass
    try:
        return probe_media(path)["duration_seconds"] or None
    except ASRError:
        return None


def _probed_bitrate(path: str, stream_index: Optional[int] = None) -> Optional[int]:
    """原音频码率（bps）：stream_index 给出时取该音轨，否则取容器整体。

    读不到（无头/流式容器）返回 None，由 target_audio_bitrate 回落 64 kbps。
    """
    try:
        info = probe_media(path)
    except ASRError:
        return None
    if stream_index is not None:
        for track in info.get("audio_tracks") or []:
            if track.get("index") == stream_index:
                return track.get("bit_rate") or None
    return info.get("bit_rate") or None


def probe_remote_duration(url: str, *, timeout: int = PROBE_REMOTE_TIMEOUT) -> Optional[float]:
    """直接对远端 URL 调 ffprobe 读时长（只读容器头，不下载整个文件）。

    audio_url 提交需要必填的 audio_duration_ms，本函数用于补全；读不出返回
    None（调用方应报错，而不是瞎填一个时长）。
    """
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ASRError(f"audio_url 必须是 http(s) 地址：{url}")
    import subprocess

    _, ffprobe = _fftools()
    command = [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", url]
    try:
        proc = subprocess.run(command, capture_output=True, timeout=timeout, **_TEXT_OUTPUT)
    except (OSError, subprocess.SubprocessError):  # 含 TimeoutExpired
        return None
    if proc.returncode != 0:
        return None
    try:
        fmt = (json.loads(proc.stdout or "{}") or {}).get("format") or {}
        duration = float(fmt.get("duration") or 0.0)
    except (TypeError, ValueError, AttributeError):
        return None
    return duration or None


def _reject_too_long(duration: float, path: str) -> None:
    raise ASRError(
        f"媒体时长超过 {MAX_DURATION_SECONDS // 3600} 小时上限：{path}"
        f"（实测 {format_timestamp(duration)}）",
        hint="请先裁剪录音后重试；任务式接口不支持超过 5 小时的媒体",
    )


def format_timestamp(seconds: float) -> str:
    """秒 → hh:mm:ss（segments 毫秒时间戳渲染前先 ÷1000）。"""
    total = int(round(max(0.0, float(seconds))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _ffmpeg_error_detail(stderr: str, returncode: int) -> str:
    """从 ffmpeg 的 stderr 里挑出**真正的原因**。

    失败时 stderr 最后一行常是 `size=... time=...` 这类进度行，直接取末行会拿到
    无意义的进度信息。优先取含 Error/Invalid/Unknown/No such 关键字的行，
    否则回退末尾 3 行拼接。
    """
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    if not lines:
        return f"exit code {returncode}"
    keywords = ("error", "invalid", "unknown", "no such", "failed", "not found")
    hits = [ln for ln in lines if any(k in ln.lower() for k in keywords)]
    if hits:
        # 同一原因可能重复出现多行，取最后一条最具体的
        return hits[-1][:300]
    return " | ".join(lines[-3:])[:300]


def _run_ffmpeg(command: list[str], what: str) -> None:
    import subprocess

    try:
        proc = subprocess.run(command, capture_output=True, timeout=CONVERT_TIMEOUT, **_TEXT_OUTPUT)
    except OSError as exc:
        raise ASRError(f"ffmpeg 执行失败（{what}）：{exc}") from exc
    except subprocess.SubprocessError as exc:
        raise ASRError(
            f"ffmpeg {what}超时或被中断",
            hint=f"单次处理上限 {CONVERT_TIMEOUT} 秒；请先裁剪音频后重试",
            retryable=False,
        ) from exc
    if proc.returncode != 0:
        raise ASRError(f"ffmpeg {what}失败：{_ffmpeg_error_detail(proc.stderr, proc.returncode)}")


def convert_to_m4a(
    input_path: str,
    output_path: str,
    *,
    audio_track: Optional[int] = None,
    bitrate: Optional[int] = None,
) -> str:
    """转码/抽轨为 m4a（AAC、16kHz、单声道 downmix），绝不覆盖原文件。

    audio_track 非 None 时仅提取该流序号的音轨（视频多音轨场景）。
    bitrate 为目标码率（bps）；缺省 64 kbps，一般由 target_audio_bitrate() 算出
    （即 min(64 kbps, 原码率)）。
    """
    ffmpeg, _ = _fftools()
    command = [ffmpeg, "-y", "-i", input_path]
    if audio_track is not None:
        command += ["-map", f"0:a:{audio_track}"]
    command += [
        "-vn", "-ac", "1", "-ar", "16000",
        "-c:a", "aac", "-b:a", str(bitrate or TARGET_AUDIO_BITRATE),
        output_path,
    ]
    what = "抽音轨" if is_video_path(input_path) else "转码压缩"
    _run_ffmpeg(command, what)
    if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
        raise ASRError(f"ffmpeg {what}未产生有效输出：{output_path}")
    return output_path


def extract_audio_track(
    video_path: str,
    output_path: str,
    *,
    audio_track: Optional[int] = None,
    bitrate: Optional[int] = None,
) -> str:
    """从视频容器抽取音轨为 m4a（AAC、16kHz、单声道；码率默认 64 kbps）。

    需要 ffmpeg/ffprobe 可用；缺失时抛中文 ASRError。
    注意：本函数不清理 output_path，失败兜底清理由调用方（prepare_audio /
    CLI）的 try/finally 负责。
    """
    return convert_to_m4a(video_path, output_path, audio_track=audio_track, bitrate=bitrate)


def _new_temp_m4a():
    import tempfile

    tmp = tempfile.NamedTemporaryFile(suffix=".m4a", delete=False)
    tmp.close()
    return tmp.name


def prepare_audio(
    path: str,
    *,
    format: str = "",
    audio_track: Optional[int] = None,
    on_event: Optional[Any] = None,
) -> dict[str, Any]:
    """本地文件预处理管线：时长校验 → 大小/格式判断 →（必要时）转码。

    返回 dict：
      - audio_path / format：提交给 submit_task 的最终路径与 format（"m4a"）；
      - cleanup：可调用对象，删除临时转码产物（无需清理时为 None）；
      - duration_seconds：音频时长（**保证 > 0**；读不出时先转码再读，仍读不出则报错）；
      - converted：是否发生了转码/抽轨；
      - audio_tracks：仅视频输入时携带的音轨清单。
    on_event(dict) 可选回调，用于向 stderr 汇报 probe_duration / audio_tracks /
    convert_audio 事件。

    音频流程（方案 4.1）：mutagen 读时长 >5h 直接拒绝；时长读不出、超大小或
    格式不受支持时，一律转成 m4a（AAC，码率 min(64 kbps, 原码率)、16 kHz 单声道，
    不覆盖原文件），然后重新读时长 —— 因为 audio_duration_ms 对提交是必填的。
    裸音频（.raw/.pcm）直接报错（无头信息，无法可靠解码）。
    视频流程（方案 4.2）：ffprobe 读时长 >5h 拒绝；多音轨且未传 audio_track 时
    抛 MultiAudioTrack 错误（要求调用方指定音轨），否则抽轨转 m4a。
    两种流程都会在**转码后**用转码产物重读时长并再校验一次 5h 上限 —— 因为源容器
    读不出时长时，只有转码后才能得知真实时长；此前无法拦截。
    """

    def emit(payload: dict[str, Any]) -> None:
        if on_event:
            on_event(payload)

    if not os.path.isfile(path):
        raise ASRError(f"文件不存在或不可读：{path}")

    ext = os.path.splitext(path)[1].lower()
    if ext in HEADERLESS_EXTENSIONS:
        raise ASRError(
            f"不支持裸音频（无头信息）文件：{path}",
            hint=(
                f"支持 {'/'.join(SUPPORTED_FORMATS)}；.raw/.pcm 裸流缺少采样率/位深/声道"
                "信息，无法可靠解码，请先转成带头信息的音频后重试"
            ),
        )

    if is_video_path(path):
        # ── 视频：一开始就用 ffprobe/ffmpeg（ffprobe 时长 + 音轨枚举 + 抽轨）
        probe = probe_media(path)
        duration = probe["duration_seconds"] or None
        tracks = probe["audio_tracks"]
        emit({"event": "probe_duration", "source": path, "duration_seconds": duration})
        if duration and duration > MAX_DURATION_SECONDS:
            _reject_too_long(duration, path)
        if not tracks:
            raise ASRError(f"视频文件不含音轨，无法转写：{path}", hint="请确认视频带有音频流")
        track_index: Optional[int] = None
        if audio_track is not None:
            positions = [i for i, t in enumerate(tracks) if t["index"] == audio_track]
            if not positions:
                available = ", ".join(str(t["index"]) for t in tracks)
                raise ASRError(
                    f"音轨序号不存在：{audio_track}（可用：{available}）",
                    hint="多音轨视频请先查看 audio_tracks 清单，再带 --audio-track <index> 重试",
                )
            track_index = positions[0]  # -map 0:a:<n> 用的是音轨内的位置序号
        elif len(tracks) > 1:
            emit({"event": "audio_tracks", "source": path, "tracks": tracks,
                  "selected": None})
            listing = "；".join(
                f"音轨 {t['index']}" + (f"（{t['language']}）" if t.get("language") else "")
                for t in tracks
            )
            raise ASRError(
                f"视频包含 {len(tracks)} 条音轨，需用 --audio-track 指定要转写的音轨：{listing}",
                result="MultiAudioTrack",
                hint="该视频包含多条音轨，请指定需要转写哪一条音轨后重试",
            )
        selected = tracks[track_index]["index"] if track_index is not None else tracks[0]["index"]
        output = _new_temp_m4a()
        try:
            bitrate = target_audio_bitrate(_probed_bitrate(path, selected))
            emit({"event": "convert_audio", "source": path, "output": output,
                  "audio_track": selected, "bitrate": bitrate})
            extract_audio_track(path, output, audio_track=track_index, bitrate=bitrate)
            size = os.path.getsize(output)
            if duration is None:
                # 源容器读不出时长时，用抽出的 m4a 补上（audio_duration_ms 必填）
                duration = probe_duration(output)
        except BaseException:
            _silent_unlink(output)
            raise
        if size > MAX_AUDIO_BYTES:
            _silent_unlink(output)
            raise ASRError(
                f"视频音轨压缩后仍超过 {MAX_AUDIO_BYTES // (1024 * 1024)} MiB 上限：{size} bytes",
                hint="请先裁剪录音后重试",
            )
        if duration is None:
            _silent_unlink(output)
            raise ASRError(
                f"无法读取视频音轨时长：{path}",
                hint="audio_duration_ms 为提交必填字段；请确认媒体未损坏后重试",
            )
        if duration > MAX_DURATION_SECONDS:
            # 源容器读不出时长时，只能在抽轨后才得知是否超限，此处补查
            _silent_unlink(output)
            _reject_too_long(duration, path)
        return {
            "audio_path": output,
            "format": "m4a",
            "cleanup": (lambda p=output: _silent_unlink(p)),
            "duration_seconds": duration,
            "converted": True,
            "audio_tracks": tracks,
        }

    # ── 音频：mutagen 轻量读时长 → 大小/格式判断 →（必要时）转码
    duration = probe_duration(path)
    emit({"event": "probe_duration", "source": path, "duration_seconds": duration})
    if duration and duration > MAX_DURATION_SECONDS:
        _reject_too_long(duration, path)

    size = os.path.getsize(path)
    direct_format = _guess_format_from_name(path)
    try:
        direct_format = normalize_format(format or direct_format)
    except ASRError:
        direct_format = ""

    # 必须转码的原因（优先级从上到下）：
    #   unknown-duration：audio_duration_ms 必填，读不出时长就必须转 m4a 后再读
    #   oversize：超过提交大小上限
    #   unsupported-format：服务端能力集不支持
    reason = ""
    if duration is None:
        reason = "unknown-duration"
    elif size > MAX_AUDIO_BYTES:
        reason = "oversize"
    elif not direct_format:
        reason = "unsupported-format"

    if not reason:
        # 时长可读、大小与格式都满足 → 原样提交（不转码）
        return {
            "audio_path": path,
            "format": direct_format,
            "cleanup": None,
            "duration_seconds": duration,
            "converted": False,
        }

    output = _new_temp_m4a()
    try:
        bitrate = target_audio_bitrate(_probed_bitrate(path))
        emit({"event": "convert_audio", "source": path, "output": output,
              "input_bytes": size, "reason": reason, "bitrate": bitrate})
        convert_to_m4a(path, output, bitrate=bitrate)
        new_size = os.path.getsize(output)
        # 转码产物带完整头信息，时长必定可读 —— 这是 audio_duration_ms 的来源
        duration = probe_duration(output)
    except BaseException as exc:
        _silent_unlink(output)
        if reason == "unknown-duration" and isinstance(exc, ASRError):
            # 读不出时长又转不了 → 多半是文件损坏或容器不受支持
            raise ASRError(
                f"无法读取音频时长，且转码失败：{path}（{exc}）",
                hint=(
                    "请确认文件未损坏，或提供带头信息的音频"
                    f"（{'/'.join(SUPPORTED_FORMATS)}）后重试"
                ),
            ) from exc
        raise
    if new_size > MAX_AUDIO_BYTES:
        _silent_unlink(output)
        raise ASRError(
            f"音频压缩后仍超过 {MAX_AUDIO_BYTES // (1024 * 1024)} MiB 上限：{new_size} bytes",
            hint="请先裁剪录音后重试",
        )
    if duration is None:
        _silent_unlink(output)
        raise ASRError(
            f"转码后仍无法读取音频时长：{path}",
            hint="audio_duration_ms 为提交必填字段；请确认音频未损坏后重试",
        )
    if duration > MAX_DURATION_SECONDS:
        # 读不出时长而转码的格式，只能在转码后才得知是否超限，此处补查
        _silent_unlink(output)
        _reject_too_long(duration, path)
    return {
        "audio_path": output,
        "format": "m4a",
        "cleanup": (lambda p=output: _silent_unlink(p)),
        "duration_seconds": duration,
        "converted": True,
    }


def _silent_unlink(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass

