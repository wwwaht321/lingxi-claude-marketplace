"""Force the WPS engine to persist a document after a semantic write.

The facades decide whether an operation mutates a document; this module only
provides the post-write save call. It never interprets kdocs-cli signatures.
"""

from __future__ import annotations

import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache

from cowrite_local import is_local_doc_id

_SAVE_API_BASE_ENV = "LINGXI_CANVAS_SAVE_API_BASE"
_SAVE_API_BASE = "https://api.wps.cn"
_SAVE_TIMEOUTS = (6.0, 12.0)  # 首次与重试的超时（秒）
_SAVE_RETRY_DELAY = 1.0
_KEYCHAIN_EXPORT_TIMEOUT = 3.0


@lru_cache(maxsize=1)
def _save_ssl_context() -> ssl.SSLContext:
    """Keep default TLS verification and add macOS system keychain CAs once."""

    context = ssl.create_default_context()
    # LibreSSL ignores these environment variables when loading default roots.
    cafile = os.environ.get("SSL_CERT_FILE") or None
    capath = os.environ.get("SSL_CERT_DIR") or None
    if cafile or capath:
        context.load_verify_locations(cafile=cafile, capath=capath)
    if sys.platform != "darwin":
        return context
    keychains = [
        "/Library/Keychains/System.keychain",
        "/System/Library/Keychains/SystemRootCertificates.keychain",
    ]
    # TODO(发布前删除): 临时加载登录钥匙串，仅为内网开发机联调。
    # 内网 DNS 把 www.kdocs.cn 解析到内网节点，证书由 WPS SRE CA 签发，这张 CA 只装在登录钥匙串里；
    # 外网用户拿到的是公网 DigiCert 证书，不需要这段。发布前删掉下面三行，恢复只读系统钥匙串。
    login_keychain = os.path.expanduser("~/Library/Keychains/login.keychain-db")
    if os.path.isfile(login_keychain):
        keychains.append(login_keychain)
    try:
        exported = subprocess.run(
            ["/usr/bin/security", "find-certificate", "-a", "-p", *keychains],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=_KEYCHAIN_EXPORT_TIMEOUT,
            check=True,
        )
        # Only import CA certificates, not personal/server leaf certificates.
        keychain = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        keychain.load_verify_locations(cadata=exported.stdout)
        certificates = keychain.get_ca_certs(binary_form=True)
        if not certificates:
            raise ValueError("macOS system keychains contain no CA certificates")
        context.load_verify_locations(
            cadata="".join(ssl.DER_cert_to_PEM_cert(cert) for cert in certificates)
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        # Retain verified TLS using the default roots if keychain export fails.
        pass
    return context


def _document_id(doc_id: str | None) -> str:
    """Return the bare document id the save API accepts, or "".

    A file id or link id is normally already the bare id. A full link carries
    it as the last path segment.
    """

    text = str(doc_id or "").strip()
    if not text:
        return ""
    if text.startswith(("http://", "https://")):
        path = urllib.parse.urlparse(text).path
        if path.endswith("/"):
            # A collection URL carries no document id.
            return ""
        text = path.rsplit("/", 1)[-1]
    return text.strip()


_NO_EDIT_SESSION = 500410001  # 没有打开的编辑会话：引擎里没有待保存的修改


def save_document(doc_id: str | None = None) -> dict:
    """Force the WPS engine to persist a document right after a write.

    Returns a status dict instead of raising, so the write's own result is
    unaffected:
      {"ok": True, "version": n}      saved (version is the saved revision)
      {"ok": True, "idle": True}      no open editing session, nothing pending
      {"ok": False, "error": text}    every attempt failed
      {"ok": None, "skipped": text}   no document id or credential
    The app id is optional: the save API resolves the document from the
    cookie, so a missing KDOCS_CLI_APP_ID must not stop the save.
    """

    sid = (os.environ.get("TMP_LX_UUID") or os.environ.get("WPS_SID") or "").strip()
    app_id = (os.environ.get("KDOCS_CLI_APP_ID") or "").strip()
    return _save(doc_id, app_id=app_id, sid=sid)


def _safe_save_text(value: object, sid: str) -> str:
    text = str(value)
    if sid:
        text = text.replace(sid, "[REDACTED]")
    for key, secret in os.environ.items():
        if secret and any(
            part in key.upper() for part in ("SID", "TOKEN", "SECRET", "TMP_LX")
        ):
            text = text.replace(secret, "[REDACTED]")
    return text[:300]


def _save_response_details(headers, data: object, sid: str) -> dict:
    details = {}
    if headers:
        for key in ("X-Request-Id", "X-Kso-Request-Id", "X-Trace-Id", "Traceparent"):
            if value := headers.get(key):
                details["request_id"] = _safe_save_text(value, sid)
                break
    if isinstance(data, dict):
        code = data.get("code")
        if isinstance(code, (str, int)):
            details["code"] = (
                _safe_save_text(code, sid) if isinstance(code, str) else code
            )
        for key in ("message", "msg", "error", "reason"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                details["reason"] = _safe_save_text(value, sid)
                break
    return details


def request_document_save(
    doc_id: str | None,
    *,
    app_id: str = "",
    sid: str,
    diagnostics: dict | None = None,
) -> bool:
    """Save or confirm an idle session; optionally expose redacted diagnostics."""
    return (
        _save(doc_id, app_id=app_id, sid=sid, diagnostics=diagnostics).get("ok") is True
    )


def _save(
    doc_id: str | None, *, app_id: str, sid: str, diagnostics: dict | None = None
) -> dict:
    if diagnostics is not None:
        diagnostics.clear()

    def failed(stage, reason, **details):
        if diagnostics is not None:
            diagnostics.clear()
            diagnostics.update(
                stage=stage, reason=_safe_save_text(reason, sid), **details
            )

    def success(result):
        if diagnostics is not None:
            diagnostics.clear()
        return result

    doc_id = _document_id(doc_id)
    if not doc_id:
        failed("precheck", "missing file_id")
        return {"ok": None, "skipped": "no document id"}
    if is_local_doc_id(doc_id):
        # 本地 WO 文档由本地编辑服务在写操作内自动落盘，不调用云端保存接口。
        return success({"ok": True, "local": True})
    sid = (sid or "").strip()
    if not sid:
        failed("precheck", "missing SID")
        return {"ok": None, "skipped": "no credential"}
    app_id = (app_id or "").strip()
    base = (os.environ.get(_SAVE_API_BASE_ENV) or _SAVE_API_BASE).rstrip("/")
    endpoint = f"{base}/v7/documents/{urllib.parse.quote(doc_id, safe='')}/save"
    if app_id:
        endpoint += "?" + urllib.parse.urlencode({"_w_appid": app_id})
    error = "unknown"
    for attempt, timeout in enumerate(_SAVE_TIMEOUTS):
        if attempt:
            time.sleep(_SAVE_RETRY_DELAY)
        request = urllib.request.Request(endpoint, data=b"", method="POST")
        request.add_header("Cookie", "wps_sid=" + sid)
        details = {}
        try:
            context = _save_ssl_context() if request.type == "https" else None
            with urllib.request.urlopen(
                request, timeout=timeout, context=context
            ) as response:
                body = response.read(4096)
                if diagnostics is not None:
                    details = _save_response_details(response.headers, None, sid)
                    details["http_status"] = response.status
        except urllib.error.HTTPError as http_error:
            with http_error:
                payload = _json(http_error.read(4096)) or {}
                details = _save_response_details(http_error.headers, payload, sid)
                details["http_status"] = http_error.code
            if payload.get("code") == _NO_EDIT_SESSION:
                return success({"ok": True, "idle": True})
            error = "HTTP {} {}".format(http_error.code, payload.get("msg") or "")
            failed("http", details.pop("reason", error), **details)
            if 400 <= http_error.code < 500:
                break
            continue
        except Exception as other:  # noqa: BLE001 - Preserve the host save retry policy.
            error = f"{type(other).__name__}: {other}"
            reason = other.reason if isinstance(other, urllib.error.URLError) else other
            stage = (
                "tls"
                if isinstance(reason, ssl.SSLError)
                else "timeout"
                if isinstance(reason, TimeoutError)
                else "network"
                if isinstance(other, urllib.error.URLError)
                else "unexpected"
            )
            failed(stage, error)
            continue
        payload = _json(body)
        if payload is None:
            error = "invalid JSON response"
            failed("parse", error, **details)
            continue
        code = payload.get("code")
        if code == 0 and type(code) is not bool:
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            return success({"ok": True, "version": data.get("version")})
        if code == _NO_EDIT_SESSION:
            return success({"ok": True, "idle": True})
        error = (
            ("code {} {}".format(code, payload.get("msg") or ""))
            if code is not None
            else "missing code in response"
        )
        details.update(_save_response_details(None, payload, sid))
        failed("business", details.pop("reason", error), **details)
    return {"ok": False, "error": error.strip()}


def _json(body: bytes) -> dict | None:
    if not body or not body.strip():
        return None
    try:
        value = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


__all__ = ["request_document_save", "save_document"]
