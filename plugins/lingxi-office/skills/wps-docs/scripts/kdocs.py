"""
wps-docs 公共底座：会话目录解析、链接/时间工具。

drive / ap / dbsheet / mindmap 业务出口一律 ``import kdocs_bridge``。
本模块不再提供 get_file_info / upload_file / delete_file 等 drive 工具。
"""

from __future__ import annotations

import inspect
import logging
import os
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from wps_http import (
    WpsSession,
    path_segment,
    sid_json,
    _missing_sid_error,
    _resolve_v5_base,
    _resolve_v7_base,
)
from wps_diagnostics import (
    DIAGNOSTIC_FIELDS,
    UpstreamValueError,
    attach_diagnostics,
    exception_diagnostics,
    failure_diagnostics,
)

SESSION_DOC_LOCATION = "应用/WPS灵犀"
_DEFAULT_CLOUD_OUTPUT_PATH = "我的云文档/WPS灵犀"
_LINGXI_API_BASE_URL = "https://lingxi.wps.cn"
_SESSION_TITLE_PLACEHOLDERS = frozenset(
    {"", "新任务", "未命名对话", "未命名任务", "未命名会话", "新对话"}
)
_V7_FILE_NOT_FOUND_CODE = 400000004
_V7_FOLDER_NOT_FOUND_CODES = (400008009, "400008009")

_CLOUD_DOC_SOURCES = ("special", "private")
_CLOUD_DOC_NAMES = frozenset({"我的云文档"})

_TIME_FIELDS = frozenset(
    {"ctime", "mtime", "create_time", "modify_time", "created_at", "modified_at"}
)


def _ts_to_iso(ts: Any) -> Optional[str]:
    if ts is None or ts == "":
        return None
    try:
        if isinstance(ts, str) and ts.isdigit():
            ts = int(ts)
        if isinstance(ts, (int, float)):
            if ts > 1e12:
                ts = ts / 1000.0
            return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    except Exception:
        return None
    return str(ts) if ts else None


def _iso_to_ts(iso: Optional[str]) -> Optional[int]:
    if not iso:
        return None
    try:
        text = iso.replace("Z", "+00:00")
        return int(datetime.fromisoformat(text).timestamp())
    except Exception:
        return None


def _format_time_china(iso_time: str) -> str:
    try:
        text = iso_time.replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        china = dt.astimezone(timezone(timedelta(hours=8)))
        return china.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return iso_time


def _normalize_times(data: Any) -> Any:
    if isinstance(data, list):
        return [_normalize_times(x) for x in data]
    if not isinstance(data, dict):
        return data
    out = dict(data)
    for key, value in list(out.items()):
        if key in _TIME_FIELDS and value is not None:
            if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
                iso = _ts_to_iso(value)
                if iso:
                    out[key] = iso
            elif isinstance(value, str) and "T" in value:
                out[key] = _format_time_china(value)
        elif isinstance(value, (dict, list)):
            out[key] = _normalize_times(value)
    return out


def _wrap(resp: Any) -> dict:
    return dict(resp) if isinstance(resp, dict) else {}


def _format_size(size_bytes: int) -> str:
    try:
        n = float(size_bytes)
    except (TypeError, ValueError):
        return str(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(n)} {unit}"
            return f"{n:.2f} {unit}"
        n /= 1024
    return f"{size_bytes} B"


def _encode_query_value(s: str) -> str:
    import urllib.parse

    return urllib.parse.quote(str(s), safe="")


def _append_link_params(url: str, file_name: str) -> str:
    if not url:
        return ""
    if not file_name:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}filename={_encode_query_value(file_name)}"


def _make_result(
    success: bool,
    data: Any = None,
    message: str = "",
    error: str = "",
    *,
    diagnostics: Optional[dict] = None,
) -> dict:
    r: dict = {"success": success}
    if data is not None:
        r["data"] = data
    if message:
        r["message"] = message
    if error:
        r["error"] = error
    return attach_diagnostics(r, diagnostics)


def _pick_drive_id(
    items: Any, *, sources: tuple[str, ...], names: frozenset[str]
) -> Optional[str]:
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("name") in names:
            did = item.get("id")
            if did:
                return str(did)
    source_set = set(sources)
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("source") in source_set:
            did = item.get("id")
            if did:
                return str(did)
    return None


def _accepts_response_meta(get_drives) -> bool:
    try:
        params = inspect.signature(get_drives).parameters
    except (TypeError, ValueError):
        return True
    for param in params.values():
        if param.kind is param.VAR_KEYWORD:
            return True
    return "response_meta" in params


def _list_user_drive_items(
    get_drives, source: str, *, response_meta: Optional[dict] = None
) -> tuple[list, Optional[str], dict]:
    params = {"allotee_type": "user", "page_size": 10, "sources": source}
    if _accepts_response_meta(get_drives):
        resp = get_drives(params, response_meta=response_meta)
    else:
        resp = get_drives(params)
    resp = resp if isinstance(resp, dict) else {}
    if resp.get("code") != 0:
        msg = resp.get("msg") or "获取云盘列表失败"
        return [], str(msg), resp
    items = (resp.get("data") or {}).get("items") or []
    return (items if isinstance(items, list) else []), None, resp


def resolve_user_drive_id(get_drives, drive_id: str) -> str:
    if drive_id != "private":
        return drive_id
    last_api_error: Optional[str] = None
    last_failed: Optional[tuple[dict, dict]] = None
    saw_success = False
    for source in _CLOUD_DOC_SOURCES:
        meta: dict = {}
        items, api_error, resp = _list_user_drive_items(
            get_drives, source, response_meta=meta
        )
        if api_error:
            last_api_error = api_error
            last_failed = (resp, meta)
            continue
        saw_success = True
        did = _pick_drive_id(items, sources=_CLOUD_DOC_SOURCES, names=_CLOUD_DOC_NAMES)
        if did:
            return did
    if not saw_success and last_api_error:
        resp, meta = last_failed or ({}, {})
        diagnostics, detail = failure_diagnostics(
            resp, response_meta=meta, stage="v7 drives precheck"
        )
        raise UpstreamValueError(detail or last_api_error, diagnostics)
    raise ValueError(f"未找到云盘: {drive_id}")


def _bridge():
    import kdocs_bridge

    return kdocs_bridge


class SessionClient:
    """会话云盘目录绑定与默认上传目录解析（非 drive 工具面）。"""

    _instance: Optional["SessionClient"] = None
    _V7_BASE = "https://api.wps.cn"

    def __new__(cls, base_url: Optional[str] = None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, base_url: Optional[str] = None):
        if hasattr(self, "_inited"):
            return
        v7_base = _resolve_v7_base(base_url)
        v5_base = _resolve_v5_base()
        session = WpsSession.from_env(base_url=_LINGXI_API_BASE_URL)
        self._v7_base = v7_base
        self._v5_base = v5_base
        self._sid = session._sid
        self._session = session
        # 初始化成功后再置 _inited：缺证失败后环境补齐可重新初始化。
        self._inited = True

    @staticmethod
    def _lingxi_api_path(path: str) -> str:
        region = os.environ.get("CC_REGION", "").strip()
        if not region or region.lower() == "prod":
            return path
        query = urllib.parse.urlencode({"x_cc_region": region})
        sep = "&" if "?" in path else "?"
        return f"{path}{sep}{query}"

    def _resolve_drive_id(self, drive_id: str) -> str:
        if drive_id != "private":
            return drive_id
        return _bridge()._resolve_private_drive_id()

    def _find_meta_v5(
        self,
        file_id: str,
        *,
        response_meta: Optional[dict] = None,
        stage: Optional[str] = None,
    ) -> tuple[str, dict]:
        stage = stage or "v5 metadata"
        if not getattr(self, "_sid", ""):
            raise _missing_sid_error(f"{stage}（file_id={file_id}，仅支持 wps_sid）")
        meta_fields: dict[str, Any] = response_meta if response_meta is not None else {}
        resp = sid_json(
            "GET",
            f"{self._v5_base}/api/v5/files/{path_segment(file_id, name='file_id')}/metadata",
            params={"with_link": "true"},
            sid=self._sid,
            response_meta=meta_fields,
        )
        if resp.get("result") != "ok":
            result_code = resp.get("result")
            errno = resp.get("errno")
            diagnostics, detail = failure_diagnostics(
                resp, response_meta=meta_fields, stage=stage
            )
            if not detail and result_code:
                detail = result_code
            if not detail and errno:
                detail = str(errno)
            raise UpstreamValueError(
                f"v5 接口无法获取文件元数据: {detail or '未知错误'}（file_id={file_id}）",
                diagnostics,
            )
        fi = resp.get("fileinfo") or {}
        drive_id = str(fi.get("groupid", "") or "")
        real_file_id = str(
            fi.get("fileid") or fi.get("file_id") or fi.get("id") or file_id
        )
        user_id = str(fi.get("userid") or fi.get("user_id") or fi.get("uid") or "")
        meta = {
            "file_id": real_file_id,
            "drive_id": drive_id,
            "name": fi.get("fname", ""),
            "size": fi.get("fsize", 0),
            "link_url": fi.get("link_url", ""),
            "link_id": fi.get("link_id", ""),
            "ctime": _ts_to_iso(fi.get("ctime")),
            "mtime": _ts_to_iso(fi.get("mtime")),
            "created_by": {"id": user_id, "name": fi.get("user_nickname", "")},
        }
        return drive_id, meta

    def _resolve_folder_drive_id(self, folder_id: str) -> str:
        if folder_id == "0":
            return _bridge()._resolve_private_drive_id()
        # 走 kdocs-cli：get-file-info 返回含 drive_id，无需 v7 HTTP 直连
        resp = _bridge().get_file_info(file_id=folder_id)
        if resp.get("success"):
            did = (resp.get("data") or {}).get("drive_id") or ""
            if did:
                return str(did)
        err = str(resp.get("error") or "")
        # 文件不存在：error 可能是错误码（数字）也可能是文案，两种都识别
        code = resp.get("code")
        if (
            code == _V7_FILE_NOT_FOUND_CODE
            or str(_V7_FILE_NOT_FOUND_CODE) in err
            or "not found" in err.lower()
            or "不存在" in err
        ):
            raise FileNotFoundError(f"文件不存在: {folder_id}")
        diagnostics = {k: resp[k] for k in DIAGNOSTIC_FIELDS if k in resp}
        raise UpstreamValueError(
            f"无法自动获取 drive_id: {err or '未知错误'}",
            diagnostics or None,
        )

    def _ensure_folder_by_path(self, folder_path: str, drive_id: Optional[str] = None) -> str:
        b = _bridge()
        did = drive_id or b._resolve_private_drive_id()
        parts = [p.strip() for p in folder_path.split("/") if p.strip()]
        if not parts:
            raise ValueError("folder_path 不能为空")
        current_id = "0"
        for part in parts:
            # 在当前层查找同名文件夹；没有则 create_folder
            found = None
            page_token = None
            while True:
                # 走 kdocs-cli：list-files 支持 filter_type=folder，无需 v7 HTTP 直连
                resp = b.list_folder_files(
                    folder_id=current_id,
                    drive_id=did,
                    page_size=500,
                    page_token=page_token,
                    filter_type="folder",
                )
                if not resp.get("success"):
                    raise ValueError(f"查询文件夹失败: {resp.get('error', '未知错误')}")
                data = resp.get("data") or {}
                for item in data.get("items") or []:
                    if item.get("name") == part and item.get("type") == "folder":
                        found = item.get("file_id") or item.get("id")
                        break
                if found:
                    break
                page_token = data.get("next_page_token")
                if not page_token:
                    break
            if not found:
                create_resp = b.create_folder(part, parent_id=current_id, drive_id=did)
                if not create_resp.get("success"):
                    raise ValueError(
                        create_resp.get("error")
                        or f"创建文件夹「{part}」失败（路径: {folder_path}）"
                    )
                found = create_resp["data"]
            current_id = found
        return current_id

    def _resolve_target_folder(
        self, folder_id: Optional[str] = None, location: Optional[str] = None
    ) -> str:
        if folder_id is not None and folder_id != "":
            return str(folder_id)
        if location:
            return _bridge().find_folder_by_path(location)
        return self._resolve_session_target_folder()

    def _session_api_url(self, session_id: str, suffix: str) -> str:
        return self._lingxi_api_path(
            "/api/aioffice/v1/sessions/"
            f"{path_segment(session_id, name='session_id')}{suffix}"
        )

    @staticmethod
    def _session_api_succeeded(response: dict) -> bool:
        if not isinstance(response, dict):
            return False
        if "code" in response:
            return response.get("code") == 0
        return response.get("result") == "ok" or response.get("v7code") == 0

    @staticmethod
    def _require_session_api_data(response: dict, operation: str) -> dict:
        if not SessionClient._session_api_succeeded(response):
            message = response.get("msg") or response.get("hint") or "未知错误"
            raise ValueError(f"{operation}失败: {message}")
        data = response.get("data")
        if not isinstance(data, dict):
            raise ValueError(f"{operation}失败: 响应 data 非对象")
        return data

    def _get_session_drive_folder(self, session_id: str) -> Optional[str]:
        data = self._require_session_api_data(
            self._session.get(self._session_api_url(session_id, "/drive_folder")),
            "查询会话云盘目录",
        )
        if not data.get("bound"):
            return None
        folder_id = str(data.get("folder_id") or "").strip()
        if not folder_id:
            raise ValueError("查询会话云盘目录失败: 已绑定目录缺少 folder_id")
        return folder_id

    def _get_session_title(self, session_id: str) -> str:
        data = self._require_session_api_data(
            self._session.get(self._session_api_url(session_id, "/title")),
            "读取会话标题",
        )
        return str(data.get("title") or "").strip()

    @staticmethod
    def _session_folder_name(title: str, session_id: str) -> str:
        title = title.strip()
        if title in _SESSION_TITLE_PLACEHOLDERS:
            return session_id
        return title or session_id

    def _wait_for_session_folder_name(self, session_id: str) -> str:
        for delay in (0, 1, 2, 3):
            if delay:
                time.sleep(delay)
            folder_name = self._session_folder_name(
                self._get_session_title(session_id), session_id
            )
            if folder_name != session_id:
                return folder_name
        return session_id

    def _create_session_folder(self, folder_name: str, session_id: str) -> str:
        if folder_name == session_id:
            return self._ensure_folder_by_path(f"{SESSION_DOC_LOCATION}/{session_id}")
        parent_id = self._ensure_folder_by_path(SESSION_DOC_LOCATION)
        result = _bridge().create_folder(folder_name, parent_id=parent_id)
        if not result.get("success"):
            raise ValueError(result.get("error") or f"创建会话目录「{folder_name}」失败")
        folder_id = str(result.get("data") or "").strip()
        if not folder_id:
            raise ValueError(f"创建会话目录「{folder_name}」失败: 未返回 folder_id")
        return folder_id

    def _resolve_bound_session_folder(self, folder_id: str, session_id: str) -> str:
        try:
            self._resolve_folder_drive_id(folder_id)
        except FileNotFoundError:
            return self._ensure_folder_by_path(f"{SESSION_DOC_LOCATION}/{session_id}")
        return folder_id

    def _get_cloud_output_location(self) -> tuple[str, str]:
        url = self._lingxi_api_path("/api/public/v1/cloud_output_location")
        try:
            resp = self._session.get(url)
        except Exception as exc:
            raise ValueError(f"查询云端存储位置失败: {exc}") from exc
        data = self._require_session_api_data(resp, "查询云端存储位置")
        path = str(data.get("path") or "").strip()
        folder_id = str(data.get("folder_id") or "").strip()
        if not path:
            return _DEFAULT_CLOUD_OUTPUT_PATH, ""
        return path, folder_id

    def _repair_cloud_output_folder_id(
        self, path: str, old_folder_id: str, folder_id: str
    ) -> None:
        if folder_id == old_folder_id:
            return
        url = self._lingxi_api_path("/api/public/v1/cloud_output_location/repair")
        try:
            response = self._session.post(
                url,
                {"path": path, "old_folder_id": old_folder_id, "folder_id": folder_id},
            )
            self._require_session_api_data(response, "回写云端存储目录 ID")
        except Exception:
            logging.getLogger(__name__).warning(
                "云端存储目录 ID 回写未生效，继续使用本次恢复的目录"
            )

    def _strip_drive_name(self, path: str) -> str:
        for name in _CLOUD_DOC_NAMES:
            if path == name:
                return ""
            if path.startswith(name + "/"):
                return path[len(name) + 1 :]
        return path

    def _ensure_child_folder(self, parent_id: str, name: str, drive_id: str) -> str:
        b = _bridge()
        page_token = None
        while True:
            resp = b.list_folder_files(
                folder_id=parent_id,
                drive_id=drive_id,
                page_size=500,
                page_token=page_token,
                filter_type="folder",
            )
            if not resp.get("success"):
                raise ValueError(f"查询会话目录失败: {resp.get('error', '未知错误')}")
            data = resp.get("data") or {}
            for item in data.get("items") or []:
                if item.get("name") == name and item.get("type") == "folder":
                    return str(item.get("file_id") or item.get("id"))
            page_token = data.get("next_page_token")
            if not page_token:
                break
        result = b.create_folder(name, parent_id=parent_id, drive_id=drive_id)
        if not result.get("success"):
            raise ValueError(result.get("error") or f"创建会话目录「{name}」失败")
        new_id = str(result.get("data") or "").strip()
        if not new_id:
            raise ValueError(f"创建会话目录「{name}」失败: 未返回 folder_id")
        return new_id

    def _resolve_session_target_folder(self) -> str:
        session_id = os.environ.get("SESSION_ID", "").strip()
        if not session_id:
            raise ValueError("缺少 SESSION_ID，无法确定默认会话云盘目录")

        path, root_folder_id = self._get_cloud_output_location()
        folder_path = self._strip_drive_name(path)
        drive_id = self._resolve_drive_id("private")

        root_id = "0"
        if folder_path:
            if root_folder_id:
                try:
                    self._resolve_folder_drive_id(root_folder_id)
                    root_id = root_folder_id
                except (FileNotFoundError, UpstreamValueError) as exc:
                    if isinstance(exc, UpstreamValueError) and (
                        exception_diagnostics(exc).get("upstream_code")
                        not in _V7_FOLDER_NOT_FOUND_CODES
                    ):
                        raise
                    root_id = self._ensure_folder_by_path(folder_path, drive_id=drive_id)
                    self._repair_cloud_output_folder_id(
                        path, root_folder_id, root_id
                    )
            else:
                root_id = self._ensure_folder_by_path(folder_path, drive_id=drive_id)

        folder_name = self._wait_for_session_folder_name(session_id)
        return self._ensure_child_folder(root_id, folder_name, drive_id)


def _get() -> SessionClient:
    return SessionClient()


WpsClient = SessionClient


def _resolve_target_folder(
    folder_id: Optional[str] = None, location: Optional[str] = None
) -> str:
    if folder_id is not None and folder_id != "":
        return str(folder_id)
    if location:
        return _bridge().find_folder_by_path(location)
    return _get()._resolve_session_target_folder()

