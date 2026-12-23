"""
wps_http.py — 本地工具：路径安全、outbound 校验、带 sid 的轻量 HTTP。

业务出网主路走 kdocs-cli（见 kdocs_bridge）；本模块保留会话目录 /
v5 元数据等残留路径所需的 sid_json、WpsSession 与 sid_download。
已移除对外的 BaseClient。
"""

import ipaddress
import os
import re
import time
import urllib.parse
from typing import Callable, Optional, TypeVar

import requests

_T = TypeVar("_T")

_UPLOAD_METHODS = frozenset({"PUT", "POST"})
_MAX_REDIRECTS = 5

_REQUEST_ID_HEADERS = (
    "x-request-id",
    "x-kso-request-id",
    "request-id",
    "x-trace-id",
)


def request_id_from_headers(headers: object) -> Optional[str]:
    if not headers:
        return None
    for name in _REQUEST_ID_HEADERS:
        value = headers.get(name)  # type: ignore[union-attr]
        if value:
            return value
    return None


def _capture_response_meta(
    response: requests.Response, meta: dict
) -> Optional[dict]:
    meta["http_status"] = response.status_code
    payload = WpsSession._try_json(response)
    if payload is None:
        meta["no_upstream_fields"] = True
    request_id = request_id_from_headers(response.headers)
    if request_id:
        meta["request_id"] = request_id
    return payload


def _retry(
    fn: Callable[[], _T],
    *,
    max_attempts: int = 3,
    delay: float = 1.0,
    backoff: float = 2.0,
) -> _T:
    """带指数退避的重试，耗尽后 raise 最后一次异常。"""
    last_exc: BaseException | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except Exception as e:
            last_exc = e
            if attempt < max_attempts:
                time.sleep(delay)
                delay *= backoff
    raise last_exc  # type: ignore


_V7_BASE = "https://api.wps.cn"
_V5_BASE = "https://365.kdocs.cn/3rd/drive"


def _resolve_sid() -> str:
    """从环境变量读取认证 SID，优先级：TMP_LX_UUID > WPS_SID。"""
    sid = _resolve_sid_optional()
    if not sid:
        raise ValueError("缺少认证凭证：请设置环境变量 TMP_LX_UUID 或 WPS_SID")
    return sid


def _resolve_sid_optional() -> str:
    """读取 wps_sid；空白视为缺失并返回空串（允许只带 kso 令牌的链路）。"""
    for key in ("TMP_LX_UUID", "WPS_SID"):
        val = (os.environ.get(key) or "").strip()
        if val:
            return val
    return ""


def _resolve_kso_token() -> str:
    """读取宿主注入的 kso 令牌（X-Kso-Token 原值，通常带 Bearer 前缀）。"""
    for key in ("TMP_LX_KSID", "KSO_TOKEN", "LINGXI_KSO_TOKEN"):
        val = (os.environ.get(key) or "").strip()
        if val:
            return val
    return ""


def _missing_sid_error(operation: str = "该操作") -> ValueError:
    """仅支持 wps_sid 的接口在调用边界的统一错误。"""
    return ValueError(
        f"{operation}需要 wps_sid 凭证：请设置环境变量 TMP_LX_UUID 或 WPS_SID"
        "（仅 TMP_LX_KSID 不支持该接口）"
    )


def _resolve_v7_base(override: Optional[str] = None) -> str:
    """解析 v7 API base URL，支持通过参数或 WPS_API_BASE 环境变量覆盖默认值。"""
    return (override or os.environ.get("WPS_API_BASE") or _V7_BASE).strip().rstrip("/")


def _resolve_v5_base(override: Optional[str] = None) -> str:
    """解析 v5 API base URL，支持通过参数或 WPS_V5_API_BASE 环境变量覆盖默认值。"""
    return (override or os.environ.get("WPS_V5_API_BASE") or _V5_BASE).rstrip("/")


def _within(path: str, root: str) -> bool:
    """path 是否等于 root 或位于 root 之内（跨盘等不可比时返回 False）。"""
    try:
        return os.path.commonpath([root, path]) == root
    except ValueError:
        return False


def _denied_roots() -> list[str]:
    """禁止读写的根：技能包目录。

    技能包是官方只读程序目录，任何情况下都不允许读写（模型 `cd` 进技能包后 cwd
    就落在技能目录内，不排除会把官方技能包写坏）。来源有两条，互为兜底：
      - SKILL_PATH（宿主注入，os.pathsep 分隔的多路径）
      - 由本文件位置反推的 wps-docs 技能根（realpath(__file__) 上溯两级）
    后者覆盖 SKILL_PATH 未注入、或 SKILL_PATH 未 realpath 而 cwd 已被解析到
    另一路径别名（如 /home/... ↔ /app/...）的情况，避免技能目录被当成可写工作区。
    卷根（/ 或 C:\\）会让所有路径都落在排除范围内，视为配置异常并忽略。
    """
    candidates: list[str] = []
    for part in os.environ.get("SKILL_PATH", "").split(os.pathsep):
        part = part.strip()
        if part:
            candidates.append(part)
    try:
        # <技能包>/wps-docs/scripts/wps_http.py → <技能包>/wps-docs
        candidates.append(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    except OSError:
        pass

    roots: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        real = os.path.realpath(os.path.abspath(candidate))
        # 卷根是配置异常，忽略；已收录的根不重复。
        if not real or real in seen or os.path.dirname(real) == real:
            continue
        seen.add(real)
        roots.append(real)
    return roots


def _workspace_hint() -> str:
    """报错提示用的工作区描述。

    WORKSPACE_DIR 优先；cwd 落在技能包等程序目录时不把它当作工作区，而是明说
    未检测到——否则报错会把技能目录说成可写工作区，误导模型写入官方技能包。
    """
    workspace = (os.environ.get("WORKSPACE_DIR") or "").strip()
    if workspace:
        return os.path.realpath(os.path.abspath(workspace))
    cwd = os.path.realpath(os.path.abspath(os.getcwd()))
    if any(_within(cwd, denied) for denied in _denied_roots()):
        return "未检测到工作区目录（WORKSPACE_DIR 未设置，且当前目录属于程序目录）"
    return cwd


def _primary_workspace() -> str:
    """默认可写工作区目录：WORKSPACE_DIR → cwd。

    两个用途：
      1. `--save-dir` 未传时的落盘目标（不用 cwd——模型 `cd` 进技能包时 cwd 就是
         技能目录，默认落盘会写坏技能包）。
      2. 路径被拒时的报错提示，告诉模型应该写到哪里。
    """
    return (os.environ.get("WORKSPACE_DIR") or "").strip() or os.getcwd()


def _allow_roots() -> list[str]:
    """本地读写允许根：WORKSPACE_DIR ∪ cwd，并排除技能包目录（SKILL_PATH）。

    WORKSPACE_DIR 由宿主注入，是工作区的权威来源；cwd 作兜底（宿主未注入
    WORKSPACE_DIR 时，cwd 通常是工作区本身）。两者都存在的场景下结果为并集：
      app-server bash / python、sandbox bash / python → WORKSPACE_DIR
      宿主未注入时 → cwd 兜底
    注意：若 WORKSPACE_DIR 缺省且 cwd 落在技能包内（模型 `cd` 进技能包），
    排除后允许根为空集合，此时会拒绝所有本地路径，不把官方技能包当成可写工作区。
    """
    roots: list[str] = []
    seen: set[str] = set()

    def _add(p: str) -> None:
        real = os.path.realpath(os.path.abspath(p))
        if real and real not in seen:
            seen.add(real)
            roots.append(real)

    workspace = (os.environ.get("WORKSPACE_DIR") or "").strip()
    if workspace:
        _add(workspace)
    _add(os.getcwd())

    denied = _denied_roots()
    return [r for r in roots if not any(_within(r, d) for d in denied)]


def resolve_workspace_path(path: str, *, must_exist: bool = False) -> str:
    """
    将路径规范到允许根目录内，防止任意文件读写。
    符号链接逃逸会在 realpath 后被 commonpath 拦截。
    允许根 = WORKSPACE_DIR ∪ cwd，技能包目录（SKILL_PATH）除外。
    """
    if not path or not isinstance(path, str):
        raise ValueError("路径不能为空")
    candidate = os.path.realpath(os.path.abspath(path))
    for root in _allow_roots():
        if _within(candidate, root):
            if must_exist and not os.path.exists(candidate):
                raise FileNotFoundError(f"文件不存在: {path}")
            return candidate
    raise ValueError(
        f"路径不在允许的工作区内: {path!r}。"
        f"本地文件只能读写工作区目录（{_workspace_hint()}），禁止写入技能包等程序目录；"
        f"相对路径以当前工作目录为基准，请优先使用绝对路径。"
    )


def safe_local_filename(file_name: str, fallback: str = "download.bin") -> str:
    """剥离路径成分，仅保留安全的单层文件名，防止目录穿越。"""
    if not file_name or not isinstance(file_name, str):
        return fallback
    name = os.path.basename(file_name.replace("\\", "/").strip())
    name = name.replace("\x00", "")
    if not name or name in (".", ".."):
        return fallback
    return name


def safe_join_dir(save_dir: str, file_name: str, fallback: str = "download.bin") -> str:
    """
    将 file_name 安全拼接到 save_dir 下。
    拒绝绝对路径、.. 穿越等会写出目录外的文件名。
    save_dir 本身也必须落在允许根目录内。
    """
    if not save_dir:
        raise ValueError("save_dir 不能为空")
    root = resolve_workspace_path(save_dir)
    safe_name = safe_local_filename(file_name, fallback=fallback)
    candidate = os.path.realpath(os.path.join(root, safe_name))
    try:
        common = os.path.commonpath([root, candidate])
    except ValueError as e:
        # 不同盘符等情况下 commonpath 会直接抛 ValueError
        raise ValueError(f"非法文件名，拒绝写入目录外: {file_name!r}") from e
    if common != root:
        raise ValueError(f"非法文件名，拒绝写入目录外: {file_name!r}")
    return candidate


_RESOURCE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def validate_resource_id(value: str, *, name: str = "id") -> str:
    """校验资源 ID 是否合法（仅字母数字 / 下划线 / 短横线，1-128 字符）。"""
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是字符串")
    if not _RESOURCE_ID_RE.match(value):
        raise ValueError(f"非法 {name}: {value!r}（仅允许字母数字/下划线/短横线，最长 128 字符）")
    return value


def path_segment(value: str | int, *, name: str = "id") -> str:
    """将值转为安全的 URL 路径片段。

    - int：转为字符串，拒绝负数
    - str：常见 WPS ID（字母数字/_/-，≤128）原样返回；
      其它字符在拒绝路径注入符号（/ \\ ? # % ..）后做 URL 编码，
    """
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"非法 {name}: {value}（不允许负数）")
        return str(value)
    s = str(value).strip()
    if not s:
        raise ValueError(f"非法 {name}: 空字符串")
    if _RESOURCE_ID_RE.match(s):
        return s
    for ch in ("/", "\\", "?", "#", "%"):
        if ch in s:
            raise ValueError(f"非法 {name}: {value!r}（包含不允许的字符: {ch!r}）")
    if ".." in s:
        raise ValueError(f"非法 {name}: {value!r}（包含不允许的字符: '..'）")
    return urllib.parse.quote(s, safe="")


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_outbound_url(url: str) -> str:
    """
    校验出站 URL，缓解 SSRF：
      - 仅允许 http/https
      - 禁止 URL 内嵌用户名密码
      - 禁止 localhost / 云元数据主机名
      - 禁止直接使用回环、链路本地、私网、保留段等 IP 字面量
      - 检查 URL 中的字面量 IP

    限制：仅检查 URL 中的字面量 IP；hostname 为域名时不做 DNS 解析后的
    resolved IP 二次校验（例如 evil.com → 169.254.169.254 无法拦截）。
    当前上传/下载 URL 多来自 WPS 服务端，风险较低；若需增强可在解析阶段补校验。
    """
    if not url or not isinstance(url, str):
        raise ValueError("无效的出站 URL")
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"不允许的 URL scheme: {parsed.scheme or '(empty)'}")
    if parsed.username or parsed.password:
        raise ValueError("出站 URL 不允许包含用户名/密码")
    host = parsed.hostname
    if not host:
        raise ValueError("出站 URL 缺少 host")
    host_l = host.lower().rstrip(".")
    if (
        host_l == "localhost"
        or host_l.endswith(".localhost")
        or host_l.endswith(".local")
        or host_l in ("metadata", "metadata.google.internal")
    ):
        raise ValueError(f"禁止访问的 host: {host}")
    try:
        ip = ipaddress.ip_address(host_l)
    except ValueError:
        return url.strip()
    if _is_blocked_ip(ip):
        raise ValueError(f"禁止访问的 IP: {host}")
    return url.strip()


def _request_with_redirect_guard(
    session: requests.Session,
    method: str,
    url: str,
    *,
    timeout: float,
    headers: Optional[dict] = None,
    headers_for_url: Optional[Callable[[str], dict]] = None,
    **kwargs,
) -> requests.Response:
    """发送请求并在每次跳转前重新校验 Location，防止重定向绕过 SSRF 检查。

    headers_for_url 存在时，每一跳都基于**实际目标 URL** 重新决定请求头；
    这样跨域重定向不会把上一跳的 X-Kso-Token 透传到下一跳。
    """
    current = validate_outbound_url(url)
    for _ in range(_MAX_REDIRECTS + 1):
        request_headers = headers_for_url(current) if headers_for_url else headers
        if request_headers is not None:
            kwargs["headers"] = request_headers
        resp = session.request(
            method,
            current,
            timeout=timeout,
            allow_redirects=False,
            **kwargs,
        )
        if not resp.is_redirect:
            return resp
        loc = resp.headers.get("Location")
        if not loc:
            return resp
        current = validate_outbound_url(urllib.parse.urljoin(current, loc))
    raise ValueError(f"重定向次数超过限制 ({_MAX_REDIRECTS})")



# ---------------------------------------------------------------------------
# 本地工具：带 sid 的轻量 HTTP（非业务出网主路；主路走 kdocs-cli）
# ---------------------------------------------------------------------------

_BASE_HEADERS = {
    "Origin": "https://365.kdocs.cn",
    "Referer": "https://365.kdocs.cn/",
}


def _normalized_host(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower().rstrip(".")


def _is_wps_host(host: str) -> bool:
    return host in ("wps.cn", "kdocs.cn") or host.endswith(
        (".wps.cn", ".kdocs.cn")
    )


def _origin_of(url: str) -> Optional[tuple[str, str, int]]:
    """返回 URL 的 (scheme, host, port)；仅接受 HTTP(S)。"""
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return None
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError:
        return None
    return scheme, host, port


class WpsSession:
    """API 会话：初始化时按业务基址设置一次凭证头与 Cookie。

    KSID 写入会话默认头，请求应使用该业务 base 下的相对路径。重定向进入
    其他源或协议降级后移除令牌，后续跳转不会重新带上。
    """

    _BASE_HEADERS = _BASE_HEADERS

    def __init__(
        self,
        sid: str = "",
        base_url: str = "",
        *,
        csrf: bool = True,
        extra_headers: Optional[dict] = None,
        kso_token: str = "",
    ):
        self._base = (base_url or _resolve_v7_base()).rstrip("/")
        self._base_origin = _origin_of(self._base)
        self._sid = (sid or "").strip()
        explicit_token = (kso_token or "").strip()
        self._kso_token = explicit_token or _resolve_kso_token()
        self._http = requests.Session()
        # 只有 wps_sid 非空时才写 Cookie：仅携带 kso 令牌的链路不应发出空 sid。
        if self._sid:
            for domain in (".kdocs.cn", ".wps.cn"):
                self._http.cookies.set("wps_sid", self._sid, domain=domain, path="/")
                if csrf:
                    self._http.cookies.set("csrf", self._sid, domain=domain, path="/")
        hdrs = dict(self._BASE_HEADERS)
        if extra_headers:
            hdrs.update(extra_headers)
        self._http.headers.update(hdrs)
        if self._kso_token:
            self._http.headers["X-Kso-Token"] = self._kso_token

    @classmethod
    def from_env(
        cls, *, base_url: str = "", csrf: bool = True
    ) -> "WpsSession":
        """从宿主环境解析一次凭证并构造会话（需要至少一种凭证）。"""
        sid = _resolve_sid_optional()
        kso_token = _resolve_kso_token()
        if not sid and not kso_token:
            raise ValueError(
                "缺少认证凭证：请设置环境变量 TMP_LX_UUID、WPS_SID 或 TMP_LX_KSID"
            )
        return cls(
            sid,
            csrf=csrf,
            kso_token=kso_token,
            base_url=base_url,
        )

    def _redirect_headers(self, base_headers: dict) -> Callable[[str], dict]:
        """返回逐跳请求头回调：跨源/降级后移除令牌且不再恢复。"""
        allow_token = True

        def headers_for_url(target: str) -> dict:
            nonlocal allow_token
            if allow_token and _origin_of(target) != self._base_origin:
                allow_token = False
            hdrs = dict(base_headers)
            if not allow_token and self._kso_token:
                # 会话默认头已带令牌，跨源后要显式覆盖删除。
                hdrs["X-Kso-Token"] = None
            return hdrs

        return headers_for_url

    def _abs_url(self, url_or_path: str) -> str:
        if url_or_path.startswith(("http://", "https://")):
            return url_or_path
        if self._base:
            return f"{self._base}{url_or_path}"
        return url_or_path

    @staticmethod
    def _try_json(r: requests.Response) -> Optional[dict]:
        if not r.content:
            return None
        try:
            data = r.json()
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _body_from(r: requests.Response, parsed: Optional[dict]) -> dict:
        if parsed is not None:
            return parsed
        if not r.content:
            return {}
        return {"code": -1, "msg": "非JSON响应", "text": (r.text or "")[:500]}

    def _parse(self, r: requests.Response) -> dict:
        return self._body_from(r, self._try_json(r))

    @staticmethod
    def _normalize_params(params: Optional[dict]) -> Optional[dict]:
        if not params:
            return params
        result = {}
        for k, v in params.items():
            if v is None:
                continue
            if isinstance(v, bool):
                result[k] = "true" if v else "false"
            elif isinstance(v, list):
                result[k] = [("true" if i is True else "false" if i is False else i) for i in v]
            else:
                result[k] = v
        return result

    def get(
        self,
        url_or_path: str,
        params: Optional[dict] = None,
        *,
        response_meta: Optional[dict] = None,
    ) -> dict:
        url = self._abs_url(url_or_path)
        base_headers = {"Content-Type": "application/json"}
        resp = _request_with_redirect_guard(
            self._http,
            "GET",
            url,
            headers_for_url=self._redirect_headers(base_headers),
            params=self._normalize_params(params),
            timeout=30,
        )
        parsed = (
            _capture_response_meta(resp, response_meta)
            if response_meta is not None
            else self._try_json(resp)
        )
        if resp.status_code >= 400:
            if parsed is not None:
                return parsed
            return {
                "code": -1,
                "msg": f"HTTP {resp.status_code}",
                "text": (resp.text or "")[:500],
            }
        return self._body_from(resp, parsed)

    def post(
        self,
        url_or_path: str,
        body: Optional[dict] = None,
        params: Optional[dict] = None,
        *,
        response_meta: Optional[dict] = None,
    ) -> dict:
        url = self._abs_url(url_or_path)
        base_headers = {"Content-Type": "application/json"}
        resp = _request_with_redirect_guard(
            self._http,
            "POST",
            url,
            headers_for_url=self._redirect_headers(base_headers),
            json=body,
            params=params,
            timeout=30,
        )
        parsed = (
            _capture_response_meta(resp, response_meta)
            if response_meta is not None
            else self._try_json(resp)
        )
        return self._body_from(resp, parsed)


def sid_session(*, csrf: bool = True, extra_headers: Optional[dict] = None, sid: Optional[str] = None) -> requests.Session:
    """构造带 wps_sid Cookie 的 requests.Session（供会话目录/附件等残留路径）。"""
    sid = sid or _resolve_sid()
    http = requests.Session()
    for domain in (".kdocs.cn", ".wps.cn"):
        http.cookies.set("wps_sid", sid, domain=domain, path="/")
        if csrf:
            http.cookies.set("csrf", sid, domain=domain, path="/")
    hdrs = dict(_BASE_HEADERS)
    if extra_headers:
        hdrs.update(extra_headers)
    http.headers.update(hdrs)
    return http


def _normalize_params(params: Optional[dict]) -> Optional[dict]:
    if not params:
        return params
    result = {}
    for k, v in params.items():
        if v is None:
            continue
        if isinstance(v, bool):
            result[k] = "true" if v else "false"
        elif isinstance(v, list):
            result[k] = [("true" if i is True else "false" if i is False else i) for i in v]
        else:
            result[k] = v
    return result


def _try_json(r: requests.Response) -> Optional[dict]:
    if not r.content:
        return None
    try:
        data = r.json()
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _parse_json_response(r: requests.Response) -> dict:
    data = _try_json(r)
    if data is not None:
        return data
    if not r.content:
        return {}
    return {"code": -1, "msg": "非JSON响应", "text": (r.text or "")[:500]}


def sid_json(
    method: str,
    url: str,
    *,
    params: Optional[dict] = None,
    json_body: Optional[dict] = None,
    data: Optional[object] = None,
    headers: Optional[dict] = None,
    csrf: bool = True,
    extra_headers: Optional[dict] = None,
    sid: Optional[str] = None,
    timeout: float = 30,
    response_meta: Optional[dict] = None,
) -> dict:
    """带 sid 的 JSON API 请求；返回解析后的 dict。"""
    http = sid_session(csrf=csrf, extra_headers=extra_headers, sid=sid)
    verb = method.upper()
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    kwargs: dict = {"headers": hdrs, "params": _normalize_params(params)}
    if json_body is not None:
        kwargs["json"] = json_body
    if data is not None:
        kwargs["data"] = data
    resp = _request_with_redirect_guard(http, verb, url, timeout=timeout, **kwargs)
    parsed = (
        _capture_response_meta(resp, response_meta)
        if response_meta is not None
        else _try_json(resp)
    )
    if resp.status_code >= 400:
        if parsed is not None:
            return parsed
        return {"code": -1, "msg": f"HTTP {resp.status_code}", "text": (resp.text or "")[:500]}
    if parsed is not None:
        return parsed
    return _parse_json_response(resp)


def download_requires_login(url: str) -> bool:
    """CLI 下载地址契约：公网返回的 wps.cn / kdocs.cn 地址需要登录。

    独立签名地址（对象存储等域）无用户凭证直接下载；不能仅凭是否带查询参数判断。
    """
    return _is_wps_host(_normalized_host(url))


def download_response(
    url: str,
    *,
    auth: bool = False,
    timeout: float = 120,
    stream: bool = False,
) -> requests.Response:
    """下载 URL，返回原始 Response。

    auth=False 用于独立签名地址：无用户凭证，但保留原有 Origin / Referer。
    auth=True 用于登录型地址：复用 SID 下载会话（csrf=False、Cookie 域限定）。
    仅 KSID 访问登录型地址时提示补充 TMP_LX_UUID 或 WPS_SID。
    """
    if auth:
        sid = _resolve_sid_optional()
        if not sid:
            raise _missing_sid_error("该下载地址")
        return sid_download_response(
            url, sid=sid, timeout=timeout, stream=stream
        )
    http = requests.Session()
    http.headers.update(_BASE_HEADERS)
    return _request_with_redirect_guard(
        http, "GET", url, timeout=timeout, stream=stream
    )


def sid_download(url: str, *, sid: Optional[str] = None, timeout: float = 120) -> bytes:
    """带 sid 下载 URL 字节（先校验 outbound，防 SSRF）。"""
    http = sid_session(csrf=False, sid=sid)
    resp = _request_with_redirect_guard(http, "GET", url, timeout=timeout)
    resp.raise_for_status()
    return resp.content


def sid_download_response(
    url: str,
    *,
    sid: Optional[str] = None,
    timeout: float = 120,
    stream: bool = False,
) -> requests.Response:
    """带 sid 下载，返回原始 Response（附件链路需要 headers / 流式读取）。"""
    http = sid_session(csrf=False, sid=sid)
    return _request_with_redirect_guard(
        http, "GET", url, timeout=timeout, stream=stream
    )


def sid_request(
    method: str,
    url: str,
    *,
    csrf: bool = True,
    extra_headers: Optional[dict] = None,
    sid: Optional[str] = None,
    timeout: float = 30,
    **kwargs,
) -> requests.Response:
    """带 sid 的原始 HTTP 请求（上传 complete / PUT 对象存储等）。"""
    http = sid_session(csrf=csrf, extra_headers=extra_headers, sid=sid)
    return _request_with_redirect_guard(http, method.upper(), url, timeout=timeout, **kwargs)
