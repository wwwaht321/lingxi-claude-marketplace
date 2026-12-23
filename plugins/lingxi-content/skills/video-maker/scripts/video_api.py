"""视频任务、文件上传和结果下载所需的 Server HTTP 客户端。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlencode

import requests


BASE_URL = "https://lingxi.wps.cn"


def _stage_log(message: str) -> None:
    """阶段日志输出到 stderr，保持 stdout 只有单份结果 JSON 的契约，不终止进程。"""
    stamp = time.strftime("%H:%M:%S")
    print(f"[video][{stamp}] {message}", file=sys.stderr, flush=True)
REQUEST_TIMEOUT = (10, 60)
UPLOAD_TIMEOUT = (10, 300)
DOWNLOAD_TIMEOUT = (10, 300)


class VideoAPIError(RuntimeError):
    """Server 或对象存储请求失败。"""


class VideoAPIClient:
    """只消费 Sandbox 已注入的身份与会话环境变量。"""

    def __init__(
        self,
        *,
        session_id: str,
        wps_sid: str,
        cc_region: str = "",
        base_url: str = BASE_URL,
        http: Any = requests,
    ) -> None:
        self.session_id = session_id.strip()
        self.wps_sid = wps_sid.strip()
        self.cc_region = cc_region.strip()
        self.base_url = base_url.rstrip("/")
        self.http = http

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

    def capabilities(self, mode: str = "") -> dict[str, Any]:
        params = {"mode": mode.strip()} if mode.strip() else None
        data = self._request("GET", self._video_path("/capabilities"), params=params)
        return self._expect_mapping(data, "能力接口返回格式错误")

    def submit(self, request: Mapping[str, Any]) -> dict[str, Any]:
        data = self._request(
            "POST",
            self._video_path("/tasks"),
            json=dict(request),
            headers={"X-Cc-Run-ID": self._resolve_run_id()},
        )
        return self._expect_mapping(data, "任务提交接口返回格式错误")

    def estimate_credits(self, videos: list[Mapping[str, Any]]) -> dict[str, Any]:
        """提交前预估智点：一次传入全部视频参数，由 Server 按定价配置计算。"""
        data = self._request("POST", self._estimate_path(), json={"videos": [dict(item) for item in videos]})
        return self._expect_mapping(data, "费用预估接口返回格式错误")

    @staticmethod
    def _resolve_run_id() -> str:
        """读取沙箱按轮次注入的 RunID，缺失时拒绝提交以避免账务无法归属。"""
        run_id = os.environ.get("LINGXI_GROUP_ID", "").strip()
        if not run_id:
            raise VideoAPIError("缺少环境变量 LINGXI_GROUP_ID，无法提交视频任务")
        return run_id

    def get_task(self, task_id: str) -> dict[str, Any]:
        data = self._request("GET", self._video_path(f"/tasks/{task_id}"))
        return self._expect_mapping(data, "任务查询接口返回格式错误")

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

    def download(self, url: str, target: Path) -> Path:
        part = target.with_name(target.name + ".part")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and target.stat().st_size > 0:
            _stage_log(f"download skip (exists) file={target.name}")
            return target
        _stage_log(f"download start file={target.name}")
        began = time.monotonic()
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
            _stage_log(
                f"download done file={target.name} "
                f"bytes={target.stat().st_size} cost={time.monotonic() - began:.1f}s"
            )
            return target
        except (OSError, requests.RequestException) as exc:
            _stage_log(
                f"download failed file={target.name} cost={time.monotonic() - began:.1f}s"
            )
            raise VideoAPIError(f"下载结果失败：{exc}") from exc
        finally:
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass

    def _video_path(self, suffix: str) -> str:
        return f"/api/aioffice/v1/cowork/sessions/{self.session_id}/video{suffix}"

    def _estimate_path(self) -> str:
        return "/api/public/v1/credits/video/estimate"

    def _upload_path(self, suffix: str) -> str:
        return f"/api/aioffice/v1/sandbox/sessions/{self.session_id}/file/upload{suffix}"

    def _url(self, path: str) -> str:
        url = f"{self.base_url}{path}"
        if self.cc_region:
            url = f"{url}?{urlencode({'x_cc_region': self.cc_region})}"
        return url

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
        except requests.RequestException as exc:
            raise VideoAPIError(f"请求 Server 失败：{exc}") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise VideoAPIError(f"Server 返回了非 JSON 响应（HTTP {response.status_code}）") from exc
        if not 200 <= response.status_code < 300:
            raise VideoAPIError(self._error_message(payload, response.status_code))
        if isinstance(payload, dict) and ("v7code" in payload or "result" in payload):
            if payload.get("v7code") not in (None, 0) or payload.get("result") not in (None, "ok"):
                raise VideoAPIError(self._error_message(payload, response.status_code))
            return payload.get("data")
        return payload

    @staticmethod
    def _expect_mapping(value: Any, message: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise VideoAPIError(message)
        return value

    @staticmethod
    def _error_message(payload: Any, status_code: int) -> str:
        if isinstance(payload, dict):
            for key in ("msg", "message", "error"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        return f"Server 请求失败（HTTP {status_code}）"
