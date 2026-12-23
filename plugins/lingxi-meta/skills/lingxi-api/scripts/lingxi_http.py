"""HTTP and authentication shared by the Lingxi CLI commands."""
import json
import os
import socket
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class CLIError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class NoRedirect(HTTPRedirectHandler):
    # Do not forward the SID to a redirect target.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api_base():
    return (os.getenv("LINGXI_API_BASE_URL") or "https://lingxi.wps.cn").rstrip("/")


def session_cookie(auth_file=None):
    sid = next((os.environ[k] for k in ("TMP_LX_UUID", "WPS_SID", "LINGXI_WPS_SID")
                if os.getenv(k)), None)
    if not sid:
        path = Path(auth_file or os.getenv("LINGXI_AUTH_FILE") or Path.home() / ".lingxi/auth.json")
        try:
            sid = json.loads(path.read_text(encoding="utf-8"))["wps_sid"]["value"]
        except (OSError, ValueError, KeyError, TypeError):
            raise CLIError(3, "未能读取当前用户的登录态")
    if not isinstance(sid, str) or not sid.strip() or any(
        ord(c) < 32 or ord(c) > 126 or c in ';"\\' for c in sid
    ):
        raise CLIError(3, "当前登录态无效")
    if " " in sid or "," in sid:
        sid = '"' + sid + '"'
    return "wps_sid=" + sid


def request(url, *, headers=None, body=None, timeout=30, limit=100 << 20, errors=None):
    try:
        req = Request(url, data=body, headers=headers or {})
        with build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            raw = response.read(limit + 1)
    except HTTPError as exc:
        exc.close()
        if errors and exc.code in errors:
            raise CLIError(5, errors[exc.code])
        if exc.code in (401, 403) and headers and "Cookie" in headers:
            raise CLIError(3, "登录态无效或已过期")
        raise CLIError(5, f"服务返回 HTTP {exc.code}")
    except (TimeoutError, socket.timeout):
        raise CLIError(4, "请求超时")
    except URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            raise CLIError(4, "请求超时")
        raise CLIError(5, "无法连接服务")
    except (HTTPException, OSError, ValueError):
        raise CLIError(5, "请求失败")
    if len(raw) > limit:
        raise CLIError(5, "服务响应超过大小限制")
    return raw


def json_object(raw):
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        raise CLIError(5, "服务响应不是有效 JSON")
    if not isinstance(value, dict):
        raise CLIError(5, "服务响应格式异常")
    return value


def json_output(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))
