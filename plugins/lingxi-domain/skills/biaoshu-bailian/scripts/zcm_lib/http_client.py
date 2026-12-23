"""Classify transient failures before converting errors to user-facing text."""
import http.client
import json
import urllib.error
import urllib.request

from .safety import error_detail, open_api, public


class TemporaryError(Exception):
    def __init__(self, delay=0):
        self.delay = max(0, int(delay)) if str(delay).isdigit() else 0


def handle_http_error(error, *, error_hints, guide_insufficient_balance, die):
    try:
        err = error_detail(json.loads(error.read()))
    except (ValueError, OSError):
        err = {}
    code = err.get("code")
    if error.code == 402 or code in ("insufficient_balance", "insufficient_points"):
        guide_insufficient_balance(err)
        return
    if code in ("trial_limit_exceeded", "fingerprint_required", "skill_trial_registration_disabled"):
        die(error_hints.get(code, "请在平台接入配置凭证。"), code=1)
    fallback = {401: "请在平台接入核对当前凭证。", 403: "请核对账号权限。",
                404: "请核对当前账号、任务和成果有效期。", 409: "请先查询原任务状态。",
                413: "文件或本批次总大小超限。", 422: "请检查文件和参数。"}
    hint = error_hints.get(code) or fallback.get(error.code, "")
    message = "" if error.code == 401 else err.get("message", "")
    die(public(f"请求失败 HTTP {error.code} {message} {hint}".strip()), code=1)


def request_json(method, url, *, headers=None, data=None, json_body=None,
                 handle_http_error_fn, die, network_error_message=None, timeout=120):
    hdrs = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    if hasattr(data, "length"):
        hdrs["Content-Length"] = str(data.length)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with open_api(req, timeout=timeout) as resp:
            if "wordprocessingml" in resp.headers.get("Content-Type", ""):
                raise SystemExit("该任务返回 Word，请获取下载链接或指定本地保存路径。")
            raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as e:
        if e.code in (408, 429, 500, 502, 503, 504) and not (e.code == 429 and url.endswith("/trial-accounts")):
            raise TemporaryError((e.headers or {}).get("Retry-After")) from None
        handle_http_error_fn(e)
    except (OSError, http.client.HTTPException, ValueError):
        raise TemporaryError() from None
