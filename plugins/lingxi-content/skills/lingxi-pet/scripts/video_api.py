"""视频任务、文件上传和结果下载所需的 Server HTTP 客户端。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlencode

import requests


try:
    import certifi
except ImportError:  # certifi 不可用时退回系统默认信任链
    certifi = None


def _system_trust_http() -> Any | None:
    """策略 1：truststore 让 ssl 直接使用操作系统信任库（钥匙串/证书存储）。

    同时解决两类常见 SSLCertVerificationError：
    1. 企业代理 MITM：代理 CA 只部署在系统信任库，certifi 里没有；
    2. 服务器未下发中间证书。truststore 未安装时返回 None 降级。
    """
    global _TRUSTSTORE_INJECTED
    try:
        import truststore

        if not _TRUSTSTORE_INJECTED:
            truststore.inject_into_ssl()
            _TRUSTSTORE_INJECTED = True
        return requests
    except ImportError:
        return None


def _ca_bundle_http() -> Any | None:
    """策略 2：环境变量显式指定的 CA bundle（REQUESTS_CA_BUNDLE / SSL_CERT_FILE）。"""
    ca_bundle = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("SSL_CERT_FILE")
    if not ca_bundle:
        return None
    session = requests.Session()
    session.verify = ca_bundle
    return session


def _certifi_http() -> Any:
    """策略 3（兜底）：certifi 根证书；不可用时退回 requests 默认行为。"""
    if certifi is None:
        return requests
    session = requests.Session()
    session.verify = certifi.where()
    return session


def _http_strategies() -> list[Any]:
    """按优先级返回可用的 HTTP 客户端候选；首个握手失败的自动换下一个。"""
    strategies: list[Any] = []
    system_trust = _system_trust_http()
    if system_trust is not None:
        strategies.append(system_trust)
    env_bundle = _ca_bundle_http()
    if env_bundle is not None:
        strategies.append(env_bundle)
    strategies.append(_certifi_http())
    return strategies


def _build_http() -> Any:
    """跨平台 HTTPS 客户端（首个候选；SSL 握手失败时由 _request 自动轮换）。"""
    return _http_strategies()[0]


_TRUSTSTORE_INJECTED = False

BASE_URL = "https://lingxi.wps.cn"
REQUEST_TIMEOUT = (10, 60)
UPLOAD_TIMEOUT = (10, 300)
DOWNLOAD_TIMEOUT = (10, 300)


class VideoAPIError(RuntimeError):
    """Server 或对象存储请求失败。"""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        error_code: int | str | None = None,
        result: str | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.error_code = error_code
        self.result = result


class VideoAPIClient:
    """只消费 Sandbox 已注入的身份与会话环境变量。"""

    def __init__(
        self,
        *,
        session_id: str,
        wps_sid: str,
        cc_region: str = "",
        base_url: str = BASE_URL,
        http: Any = None,
    ) -> None:
        self.session_id = session_id.strip()
        self.wps_sid = wps_sid.strip()
        self.cc_region = cc_region.strip()
        self.base_url = base_url.rstrip("/")
        self.http = http if http is not None else _build_http()

    @classmethod
    def from_environment(cls, **kwargs: Any) -> "VideoAPIClient":
        session_id = os.environ.get("SESSION_ID", "").strip()
        wps_sid = os.environ.get("TMP_LX_UUID", "").strip()
        if not session_id:
            raise VideoAPIError("缺少环境变量 SESSION_ID，无法确定当前会话")
        if not wps_sid:
            raise VideoAPIError("缺少环境变量 TMP_LX_UUID，无法完成身份鉴权")
        return cls(
            session_id=session_id,
            wps_sid=wps_sid,
            cc_region=os.environ.get("CC_REGION", ""),
            **kwargs,
        )

    def capabilities(self) -> dict[str, Any]:
        data = self._request("GET", self._video_path("/capabilities"))
        return self._expect_mapping(data, "能力接口返回格式错误")

    def submit(self, request: Mapping[str, Any]) -> dict[str, Any]:
        data = self._request("POST", self._video_path("/tasks"), json=dict(request))
        return self._expect_mapping(data, "任务提交接口返回格式错误")

    def get_task(self, task_id: str) -> dict[str, Any]:
        data = self._request("GET", self._video_path(f"/tasks/{task_id}"))
        return self._expect_mapping(data, "任务查询接口返回格式错误")

    def recent(self) -> list[dict[str, Any]]:
        data = self._request("GET", self._video_path("/tasks"))
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise VideoAPIError("最近任务接口返回格式错误")
        return data

    def prepare_upload(self, request: Mapping[str, Any]) -> dict[str, Any]:
        data = self._request("POST", self._upload_path("/prepare"), json=dict(request))
        return self._expect_mapping(data, "文件上传准备接口返回格式错误")

    def complete_upload(self, request: Mapping[str, Any]) -> dict[str, Any]:
        data = self._request("POST", self._upload_path("/complete"), json=dict(request))
        return self._expect_mapping(data, "文件上传确认接口返回格式错误")

    def put_file(
        self,
        *,
        url: str,
        method: str,
        headers: Mapping[str, str],
        path: Path,
    ) -> None:
        try:
            with path.open("rb") as stream:
                response = self.http.request(
                    method or "PUT",
                    url,
                    headers=dict(headers),
                    data=stream,
                    timeout=UPLOAD_TIMEOUT,
                )
        except (OSError, requests.RequestException) as exc:
            raise VideoAPIError(f"上传文件失败：{exc}") from exc
        if not 200 <= response.status_code < 300:
            raise VideoAPIError(f"上传文件失败：对象存储返回 HTTP {response.status_code}")

    def download(self, url: str, target: Path, *, refresh: bool = False) -> Path:
        """下载远端结果到 target；refresh=True 时忽略已存在的同名文件强制重下（.part 机制保证失败不破坏旧文件）。"""
        part = target.with_name(target.name + ".part")
        target.parent.mkdir(parents=True, exist_ok=True)
        if not refresh and target.is_file() and target.stat().st_size > 0:
            return target
        try:
            response = self.http.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT)
            if not 200 <= response.status_code < 300:
                raise VideoAPIError(f"下载结果失败：远端返回 HTTP {response.status_code}")
            with part.open("wb") as stream:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        stream.write(chunk)
            if part.stat().st_size <= 0:
                raise VideoAPIError("下载结果失败：远端返回了空文件")
            part.replace(target)
            return target
        except (OSError, requests.RequestException) as exc:
            raise VideoAPIError(f"下载结果失败：{exc}") from exc
        finally:
            # The completed download is moved into place. On failure retain
            # the uniquely named partial file; cleanup is never correctness.
            pass

    def _video_path(self, suffix: str) -> str:
        return f"/api/aioffice/v1/cowork/sessions/{self.session_id}/video{suffix}"

    def _upload_path(self, suffix: str) -> str:
        return f"/api/aioffice/v1/sandbox/sessions/{self.session_id}/file/upload{suffix}"

    def _url(self, path: str) -> str:
        url = f"{self.base_url}{path}"
        if self.cc_region:
            url = f"{url}?{urlencode({'x_cc_region': self.cc_region})}"
        return url

    def _rotate_http_on_ssl_error(self) -> Any | None:
        """SSL 握手失败时轮换到下一个证书策略；全部用尽返回 None。"""
        candidates = _http_strategies()
        try:
            index = candidates.index(self.http)
        except ValueError:
            index = -1
        for candidate in candidates[index + 1:]:
            if candidate is not self.http:
                self.http = candidate
                return candidate
        return None

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = dict(kwargs.pop("headers", {}))
        headers.setdefault("Accept", "application/json")
        headers.setdefault("Connection", "keep-alive")
        try:
            response = self.http.request(
                method,
                self._url(path),
                headers=headers,
                cookies={"wps_sid": self.wps_sid},
                timeout=REQUEST_TIMEOUT,
                **kwargs,
            )
        except requests.exceptions.SSLError as exc:
            rotated = self._rotate_http_on_ssl_error()
            if rotated is None:
                raise VideoAPIError(f"请求 Server 失败：{exc}") from exc
            response = self.http.request(
                method,
                self._url(path),
                headers=headers,
                cookies={"wps_sid": self.wps_sid},
                timeout=REQUEST_TIMEOUT,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise VideoAPIError(f"请求 Server 失败：{exc}") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise VideoAPIError(
                f"Server 返回了非 JSON 响应（HTTP {response.status_code}）",
                http_status=response.status_code,
            ) from exc
        if not 200 <= response.status_code < 300:
            raise VideoAPIError(
                self._error_message(payload, response.status_code),
                http_status=response.status_code,
                error_code=self._error_code(payload),
                result=self._error_result(payload),
            )
        if isinstance(payload, dict) and ("v7code" in payload or "result" in payload):
            if payload.get("v7code") not in (None, 0) or payload.get("result") not in (None, "ok"):
                raise VideoAPIError(
                    self._error_message(payload, response.status_code),
                    http_status=response.status_code,
                    error_code=self._error_code(payload),
                    result=self._error_result(payload),
                )
            return payload.get("data")
        return payload

    @staticmethod
    def _expect_mapping(value: Any, message: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise VideoAPIError(message)
        return value

    @staticmethod
    def _error_code(payload: Any) -> int | str | None:
        if not isinstance(payload, dict):
            return None
        for key in ("v7code", "code", "error_code", "errcode"):
            value = payload.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, int) and value != 0:
                return value
            if isinstance(value, str) and value.strip() and value.strip() != "0":
                return value.strip()
        return None

    @staticmethod
    def _error_result(payload: Any) -> str | None:
        if not isinstance(payload, dict):
            return None
        value = payload.get("result")
        if isinstance(value, str) and value.strip() and value.strip() != "ok":
            return value.strip()
        return None

    @staticmethod
    def _error_message(payload: Any, status_code: int) -> str:
        if isinstance(payload, dict):
            for key in ("msg", "message", "error"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        return f"Server 请求失败（HTTP {status_code}）"
