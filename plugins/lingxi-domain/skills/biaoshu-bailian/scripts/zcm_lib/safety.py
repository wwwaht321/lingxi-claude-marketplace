"""Sanitize user-visible payloads without changing the authenticated request."""
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

_PRIVATE = {"decision_analysis", "app_key", "api_key", "key_plain", "trial_app_key", "x_app_key", "bind_key",
            "recharge_url", "bind_url", "authorization", "access_token", "refresh_token",
            "key_hash", "password", "sms_code", "payment_code"}
_SECRET = re.compile(r"(?i)bk_(?:live|trial)_[\w-]+|https?://[^\s<>]*[?&](?:bind_key|app_key|api_key)=[^\s<>]*")
_HEADER = re.compile(r"(?i)(?:x-app-key|app_key|api_key|bind_key|authorization)[\"']?\s*[:=]\s*[\"']?(?:Bearer\s+)?[^\s,}\"'&]+")


def public(value):
    if isinstance(value, dict):
        return {k: public(v) for k, v in value.items()
                if str(k).lower().replace("-", "_") not in _PRIVATE}
    if isinstance(value, list):
        return [public(v) for v in value]
    if isinstance(value, str):
        return _HEADER.sub("[已隐藏]", _SECRET.sub("[已隐藏]", value))
    return value


def checked_base(url):
    parsed = urlsplit(url)
    local = parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or not (local or parsed.scheme == "https")):
        raise SystemExit("请检查平台地址，使用 HTTPS 或本机调试地址。")
    return url.rstrip("/")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def open_api(request, timeout=60):
    """Never forward authenticated headers or uploads to a redirect target."""
    return build_opener(NoRedirect()).open(request, timeout=timeout)


def error_detail(payload):
    if not isinstance(payload, dict):
        return {}
    item = payload.get("error") or payload.get("detail") or payload
    if isinstance(item, str):
        item = {"message": item}
    return public(item) if isinstance(item, dict) else {}
