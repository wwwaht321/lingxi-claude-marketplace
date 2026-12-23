"""wps-docs → kdocs-cli 桥接层：drive / ap(otl) / dbsheet / mindmap 统一出口。

文件分区（按下方横幅搜索）：
  0. 公共     — CLI 定位、_call / normalize（无业务 HTTP 回退）
  1. DRIVE    — 云盘 list/search/upload/download/delete/… + upload_mindmap
  2. AP/OTL   — 智能文档 create_doc / block_* / download_otl / …
  3. DBSHEET  — 多维表 schema / records / sheets / views / …
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional
import base64
import mimetypes
import re
import struct
import zipfile
import xml.etree.ElementTree as ET
from urllib.parse import quote, urlparse
from uuid import uuid4

import requests

from wps_http import (
    WpsSession,
    download_requires_login,
    download_response,
    path_segment,
    request_id_from_headers,
    _primary_workspace,
    _resolve_sid_optional,
    _resolve_v5_base,
    _resolve_v7_base,
    resolve_workspace_path,
    safe_join_dir,
    safe_local_filename,
    sid_download_response,
)

from wps_diagnostics import (
    UpstreamRuntimeError,
    attach_diagnostics,
    redact_free_text_urls,
    v7_metadata_error_type,
)

# =============================================================================
# 0. 公共：CLI 基础设施（各域共用；业务出网只走 kdocs-cli）
# =============================================================================

_drive_id_cache: dict[str, str] = {}


def _detect_os() -> str:
    system = platform.system().lower()
    return {"darwin": "darwin", "windows": "windows", "linux": "linux"}.get(
        system, system
    )


def _serverdir() -> Path:
    home = Path.home()
    if _detect_os() == "windows":
        return home / "AppData" / "Roaming" / "WPS 灵犀" / "serverdir"
    if _detect_os() == "darwin":
        return home / "Library" / "Application Support" / "WPS 灵犀" / "serverdir"
    raise RuntimeError("当前暂不支持该平台")


def _serverdir_cli_path() -> Path:
    name = "kdocs-cli.exe" if _detect_os() == "windows" else "kdocs-cli"
    return _serverdir() / name


def _ensure_kdocs_cli() -> Path:
    """返回宿主配置的 CLI；旧客户端兼容查找 serverdir 中已有的 CLI。"""
    configured = (os.environ.get("KDOCS_CLI_PATH") or "").strip()
    if configured:
        cli = Path(configured).expanduser().resolve()
        if not cli.is_file():
            raise RuntimeError(f"kdocs-cli 未找到: {cli}")
        return cli
    cli = _serverdir_cli_path()
    if not cli.is_file():
        raise RuntimeError(f"kdocs-cli 未找到: {cli}；请设置 KDOCS_CLI_PATH")
    return cli


# 调用方 Skill 标识：多个 Skill（如 wps-docs、wps-cowrite）共用同一个 kdocs-cli 时，
# 服务端据此区分调用来源。CLI 会将其作为 X-Client-Component header 上报
# （见 kdocs-cli client.go 的 resolveClientComponent）。
CLIENT_COMPONENT = "wps-docs"


def _cli_env() -> dict[str, str]:
    """构造 kdocs-cli 子进程环境：在宿主环境上注入调用方 Skill 标识。

    只作用于本次子进程，不修改当前进程的 os.environ，避免同机其他 Skill
    调用 CLI 时串味（例如同一 Python 进程先后为两个 Skill 转发）。
    """
    env = dict(os.environ)
    env["KDOCS_CLIENT_COMPONENT"] = CLIENT_COMPONENT
    return env


def _permission_error(message: Any) -> bool:
    text = str(message or "").lower()
    return any(
        token in text
        for token in (
            "无权限",
            "申请访问权限",
            "权限不足",
            "permission denied",
            "access denied",
        )
    )


def _failure(
    error: Any,
    data: Any,
    *,
    code: Any = None,
    tool: Any = None,
    diagnostics: Optional[dict] = None,
) -> dict:
    """构造失败信封；保留 code / tool 供上层按错误码分流。"""
    result: dict[str, Any] = {"success": False, "error": str(error), "data": data}
    if code not in (None, 0, "0"):
        result["code"] = code
    if tool:
        result["tool"] = tool
    if _permission_error(error):
        result["error_type"] = "permission"
    return attach_diagnostics(result, diagnostics)


def _cli_diagnostics(
    layer: dict[str, Any], *, stage: str = "kdocs-cli", exit_code: Optional[int] = None
) -> dict:
    """从实际失败的那一层提取诊断字段。"""
    code = layer.get("code")
    diagnostics = {
        "stage": stage,
        "exit_code": exit_code,
        "upstream_code": code,
        "upstream_errno": layer.get("errno"),
        "upstream_result": layer.get("result"),
        "upstream_message": layer.get("msg") or layer.get("message"),
        "hint": layer.get("hint"),
    }
    if code in (429001, "429001"):
        diagnostics["upstream_error_type"] = "RateLimiter"
    permission_type = v7_metadata_error_type(code)
    if permission_type and "upstream_error_type" not in diagnostics:
        diagnostics["upstream_error_type"] = permission_type
    return diagnostics


def _exit_code_failure(*, exit_code: int, stderr: str, data: Any) -> dict:
    safe_stderr = redact_free_text_urls(stderr)
    return _failure(
        safe_stderr or f"kdocs-cli 退出码 {exit_code}",
        data,
        diagnostics={
            "stage": "kdocs-cli process",
            "exit_code": exit_code,
            "upstream_message": safe_stderr or None,
        },
    )


_STATUS_KEYS = ("code", "errno", "success", "error")

# 真信封的 code/errno 是数字或数字字符串；业务字段可能叫 code 但值是任意文本
_NUMERIC_STATUS_KEYS = ("code", "errno")
_ENVELOPE_COMPANION_KEYS = ("msg", "message", "data", "tool", "hint")


def _is_numeric_status(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, str) and value.strip().lstrip("-").isdigit()


def _has_status_wrapper(raw: dict) -> bool:
    """输出是否带状态字段（即 CLI 用 code/msg 包装了一层）。

    kdocs-cli 2.9.9 成功时直接输出工具结果对象，如 {"file_id": ..., "name": ...}；
    旧版则在外面多包一层 {"code": 0, "msg": ..., "data": {...}}。

    判定分两类，避免把业务字段当成信封：

    - success / error：语义专属于信封，出现即认定（业务数据极少用这两个顶层键）
    - code / errno：仅当值形如状态码（数字或数字字符串），且伴有一个信封特征键
      （msg / message / data / tool / hint）时才认定。否则 {"code": "A001", "name": "x"}
      这种「记录里有编码列」的合法业务数据会被误判为失败。
    """
    if raw.get("success") is not None or raw.get("error"):
        return True
    for key in _NUMERIC_STATUS_KEYS:
        if key in raw and _is_numeric_status(raw[key]):
            if any(k in raw for k in _ENVELOPE_COMPANION_KEYS):
                return True
    return False


def _parse_stderr_envelope(stderr: str) -> Optional[dict]:
    """把 stderr 上的结构化错误信封解析出来；不是信封则返回 None。

    kdocs-cli 失败时按 Agent I/O 契约输出单行 JSON 到 stderr，例如
    {"code":400100,"message":"...","tool":"dbsheet.list_records"}。
    直接 raise 会把 code 压成字符串，导致上层无法按错误码分流。
    """
    if not stderr:
        return None
    text = stderr.strip()
    if not text.startswith("{"):
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, dict) and _has_status_wrapper(parsed):
        return parsed
    return None


def _response_error(raw: dict) -> Optional[str]:
    """按 kdocs-cli 的成功约定返回失败原因；无错误返回 None。

    成功约定：无 error，success 不为 false，code 与 errno（若存在）都为 0。
    """
    if raw.get("error"):
        return str(raw.get("error"))
    if raw.get("success") is False:
        return str(raw.get("msg") or raw.get("message") or "kdocs-cli 返回失败")
    # code 与 errno 同时存在时两者都要检查；只看其一会漏判。
    for key in ("code", "errno"):
        value = raw.get(key)
        if value not in (None, 0, "0"):
            return str(raw.get("msg") or raw.get("message") or f"错误码 {value}")
    return None


def _unwrap_and_check(raw: dict, *, returncode: int = 0, stderr: str = "") -> dict:
    """逐层剥 data，并在每一层先判失败。

    CLI 可能把结果包多层（如 data 里再包一层 HTTP 结果），任何一层的
    error / success:false / 非零 code|errno 都必须判失败，否则会漏掉中间层错误。
    kdocs-cli 2.9.9 直接输出工具结果对象时没有状态字段，整体即结果。
    """
    if not _has_status_wrapper(raw):
        # 输出即工具结果对象本身，不解包。
        if returncode != 0:
            return _exit_code_failure(exit_code=returncode, stderr=stderr, data=raw)
        return {"success": True, "data": raw, "message": "成功"}

    current: Any = raw
    for _ in range(12):
        if not isinstance(current, dict):
            break
        error = _response_error(current)
        if error is not None:
            return _failure(
                error,
                current.get("data"),
                code=current.get("code", current.get("errno")),
                tool=current.get("tool"),
                diagnostics=_cli_diagnostics(current, exit_code=returncode),
            )
        if "data" not in current:
            break
        current = current["data"]

    message = raw.get("msg") or raw.get("message") or ""
    if returncode != 0:
        return _exit_code_failure(exit_code=returncode, stderr=stderr, data=current)
    return {"success": True, "data": current, "message": message or "成功"}


def normalize_response(
    raw: dict, *, returncode: int = 0, stderr: str = ""
) -> dict:
    return _unwrap_and_check(raw, returncode=returncode, stderr=stderr)


def _kdocs_cli_call_tool_name(service: str, action: str) -> str:
    """将 bridge 的 (service, kebab-action) 映射为 ``kdocs-cli call`` 的 API 工具名。"""
    snake = action.replace("-", "_")
    if service == "drive":
        return snake
    return f"{service}.{snake}"


def _run_kdocs_cli(
    service: str, action: str, payload: Optional[dict] = None, *, timeout: int = 60
) -> tuple[dict, int, str]:
    """执行 kdocs-cli，返回 (stdout 解析后的 JSON, 退出码, stderr)。

    退出码非 0 但 stdout 是合法 JSON 时不在这里抛错：交给 normalize_response 归一化，
    以保留原始 data 与 error_type=permission。只有 stdout 为空或非 JSON 才抛错。

    Agent I/O 约定：成功时 stdout 为 API ``data``（可为对象 / 数组 / 标量 / ``null``）。
    本桥接层后续按 dict 归一化；成功且载荷为 ``null`` 时视为空对象 ``{}``（如 delete-file）。

    经 ``call <tool_name>`` 调用 SkillHub REST，避免旧 CLI 无 embed 子命令时 ``unknown action``。
    """
    cli = _ensure_kdocs_cli()
    prefix: list[str]
    if cli.suffix.lower() == ".py":
        prefix = [sys.executable, str(cli)]
    else:
        prefix = [str(cli)]
    tool_name = _kdocs_cli_call_tool_name(service, action)
    cmd = [*prefix, "call", tool_name]
    tmp_path: Optional[str] = None
    try:
        if payload is not None:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".json", delete=False, encoding="utf-8"
            ) as handle:
                json.dump(payload, handle, ensure_ascii=False)
                tmp_path = handle.name
            cmd.extend(["--file", tmp_path])
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_cli_env(),
        )
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)
    stdout, stderr = (result.stdout or "").strip(), (result.stderr or "").strip()

    def _process_failure(detail: str, *, safe_stderr: Any) -> UpstreamRuntimeError:
        return UpstreamRuntimeError(
            detail,
            {
                "stage": "kdocs-cli process",
                "exit_code": result.returncode,
                "upstream_message": safe_stderr or None,
            },
        )

    if not stdout:
        # CLI 失败时按 Agent I/O 契约把结构化错误写到 stderr。
        structured = _parse_stderr_envelope(stderr)
        if structured is not None:
            return structured, result.returncode, stderr
        safe_stderr = redact_free_text_urls(stderr)
        raise _process_failure(
            safe_stderr or f"kdocs-cli 退出码 {result.returncode}",
            safe_stderr=safe_stderr,
        )
    try:
        raw = json.loads(stdout)
    except json.JSONDecodeError as e:
        safe_stderr = redact_free_text_urls(stderr)
        safe_stdout = redact_free_text_urls(stdout)[:500]
        detail = f"\nstderr: {safe_stderr}" if safe_stderr else ""
        raise _process_failure(
            f"kdocs-cli 输出非 JSON: {safe_stdout}{detail}",
            safe_stderr=safe_stderr,
        ) from e
    if raw is None:
        if result.returncode != 0:
            safe_stderr = redact_free_text_urls(stderr)
            raise _process_failure(
                safe_stderr or f"kdocs-cli 退出码 {result.returncode}",
                safe_stderr=safe_stderr,
            )
        raw = {}
    if not isinstance(raw, dict):
        safe_stderr = redact_free_text_urls(stderr)
        raise _process_failure(
            f"kdocs-cli 输出非 JSON 对象: {redact_free_text_urls(stdout)[:500]}",
            safe_stderr=safe_stderr,
        )
    return raw, result.returncode, stderr


def _resolve_private_drive_id() -> str:
    """解析私人「我的云文档」drive_id（会话/目录解析用；非业务工具面）。

    优先走 kdocs-cli：list-my-files 的返回顶层带 drive_id（及其条目也带）。
    CLI 结构化失败、成功但缺少 drive_id、或 CLI 无法定位/执行时，回退到
    v7 盘查询；该回退只用于读取盘 ID，不触发写操作重放。
    """
    cached = _drive_id_cache.get("__private__")
    if cached:
        return cached

    # 主路径：CLI
    try:
        result = list_my_files(page_size=1)
    except UpstreamRuntimeError:
        raise
    except (RuntimeError, OSError):
        result = None

    if isinstance(result, dict) and result.get("success"):
        data = result.get("data") or {}
        did = str(data.get("drive_id") or "").strip()
        if not did:
            for it in data.get("items") or []:
                cand = str((it or {}).get("drive_id") or "").strip()
                if cand:
                    did = cand
                    break
        if did:
            _drive_id_cache["__private__"] = did
            return did

    # 回退：v7 API（只读盘 ID）；仅 KSID 时同样通过 API 会话携带令牌
    from kdocs import resolve_user_drive_id

    base = _resolve_v7_base()
    session = WpsSession.from_env(base_url=base)

    def get_drives(params: dict, response_meta: Optional[dict] = None) -> dict:
        return session.get(
            "/v7/drives",
            params=params,
            response_meta=response_meta,
        )

    did = resolve_user_drive_id(get_drives, "private")
    _drive_id_cache["__private__"] = did
    return did


def _is_numeric_id(file_id: str) -> bool:
    """纯数字 ID 属 v5 体系，v7 接口不认。"""
    try:
        int(str(file_id).strip())
        return True
    except (TypeError, ValueError):
        return False


def _resolve_v7_id_from_v5(file_id: str) -> tuple[str, str]:
    """v5 数字 ID → (v7 真实文件 ID, drive_id)。"""
    from kdocs import _get

    client = _get()
    try:
        drive_id, meta = client._find_meta_v5(file_id)
    except Exception:
        return "", ""
    link_id = str((meta or {}).get("link_id") or "")
    if not link_id:
        return "", drive_id or ""
    try:
        base = _resolve_v7_base()
        response = WpsSession.from_env(base_url=base).get(
            f"/v7/links/{link_id}/meta"
        )
    except Exception:
        return "", drive_id or ""
    if response.get("code") != 0:
        return "", drive_id or ""
    data = response.get("data") or {}
    v7_file_id = str(data.get("file_id") or "")
    v7_drive_id = str(data.get("drive_id") or "")
    return v7_file_id, (v7_drive_id or drive_id or "")


def _resolve_drive_id(folder_id: str) -> str:
    """解析目录所在盘 ID（仅限非数字 ID；数字目录在 list_folder_files 入口转换）。"""
    if folder_id in _drive_id_cache:
        return _drive_id_cache[folder_id]
    if folder_id == "0":
        drive_id = _resolve_private_drive_id()
    else:
        # 走 kdocs-cli get-file-info 拿 drive_id，不做 v7 HTTP 直连
        info = get_file_info(folder_id)
        data = info.get("data") or {}
        drive_id = str(data.get("drive_id") or "") if info.get("success") else ""
        if not drive_id:
            raise ValueError(
                f"无法自动获取 drive_id，请确认 folder_id 正确且有访问权限: "
                f"{info.get('error') or '未返回 drive_id'}"
            )
    _drive_id_cache[folder_id] = drive_id
    return drive_id


def _payload(**kwargs: Any) -> dict:
    return {key: value for key, value in kwargs.items() if value is not None}


def _call(
    service: str,
    action: str,
    payload: dict,
    *,
    message: Optional[str] = None,
    timeout: int = 60,
) -> dict:
    raw, returncode, stderr = _run_kdocs_cli(service, action, payload, timeout=timeout)
    result = normalize_response(raw, returncode=returncode, stderr=stderr)
    if result["success"] and message:
        result["message"] = message
    return result


def _time(value: Any) -> Optional[str]:
    try:
        timestamp = int(value)
    except (TypeError, ValueError):
        return value if isinstance(value, str) and value else None
    if timestamp <= 0:
        return None
    if timestamp > 10**12:
        timestamp //= 1000
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _item(
    item: dict, *, include_parent: bool = True, prefer_real_file_id: bool = False
) -> dict:
    from kdocs import _append_link_params

    row = dict(item)
    if isinstance(row.get("file"), dict):
        for key, value in row.pop("file").items():
            row.setdefault(key, value)
    if prefer_real_file_id:
        file_id = row.get("id") or row.get("file_id")
    else:
        file_id = row.get("file_id") or row.get("link_id") or row.get("id")
    name = row.get("name") or ""
    result = {
        key: value
        for key, value in (
            ("file_id", file_id),
            ("name", name),
            ("type", row.get("type")),
            ("drive_id", row.get("drive_id")),
        )
        if value not in (None, "")
    }
    if include_parent and row.get("parent_id") not in (None, ""):
        result["parent_id"] = row["parent_id"]
    link_url = _append_link_params(str(row.get("link_url") or ""), name)
    if link_url:
        result["link_url"] = link_url
    for key in ("ctime", "mtime", "otime"):
        if value := _time(row.get(key)):
            result[key] = value
    for key in ("file_src", "highlights"):
        if row.get(key) is not None:
            result[key] = row[key]
    return result


def _items(
    data: Any, *, latest: bool = False, prefer_real_file_id: bool = False
) -> Any:
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return data
    result: dict[str, Any] = {
        "items": [
            _item(
                item,
                include_parent=not latest,
                prefer_real_file_id=prefer_real_file_id,
            )
            if isinstance(item, dict)
            else item
            for item in data["items"]
        ],
        "next_page_token": data.get("next_page_token", ""),
    }
    if "total" in data:
        result["total"] = data["total"]
    # list-my-files 顶层带 drive_id（私人云盘 ID），会话目录解析依赖它，不能丢
    if data.get("drive_id"):
        result["drive_id"] = data["drive_id"]
    if data.get("drive_source"):
        result["drive_source"] = data["drive_source"]
    return result


# =============================================================================
# 1. DRIVE — 云盘工具（kdocs-cli drive.*；对外函数名与旧契约对齐）
#    含：list / search / rename / copy / move / upload / download / delete /
#        create_folder / find_folder_by_path / upload_mindmap（入口）
# =============================================================================


def list_folder_files(
    folder_id: str,
    drive_id: Optional[str] = None,
    page_size: int = 100,
    page_token: Optional[str] = None,
    filter_type: Optional[str] = None,
    order: Optional[str] = None,
    order_by: Optional[str] = None,
    with_permission: Optional[bool] = None,
) -> dict:
    if folder_id != "0" and _is_numeric_id(folder_id):
        if not _resolve_sid_optional():
            return {
                "success": False,
                "error": (
                    "数字目录 ID 转换需要 TMP_LX_UUID 或 WPS_SID，"
                    "也可改用真实文件 ID"
                ),
            }
        real_id, resolved_drive_id = _resolve_v7_id_from_v5(folder_id)
        if not real_id:
            return {
                "success": False,
                "error": (
                    f"文件夹 {folder_id} 是数字形态 ID，无法换出真实文件 ID，"
                    "因此不能直接列目录。"
                    "请改用真实文件 ID；或先 drive search-files --keyword <文件夹名> "
                    "--file-type folder 查找。"
                ),
            }
        folder_id = real_id
        drive_id = drive_id or resolved_drive_id

    result = _call(
        "drive",
        "list-files",
        _payload(
            drive_id=drive_id or _resolve_drive_id(folder_id),
            parent_id=folder_id,
            page_size=page_size,
            page_token=page_token,
            filter_type=filter_type,
            order=order,
            order_by=order_by,
            with_permission=with_permission,
        ),
    )
    if result["success"] and result.get("data"):
        result["data"] = _items(result["data"], prefer_real_file_id=True)
        result["message"] = (
            f"获取到 {len((result['data'] or {}).get('items') or [])} 个文件"
        )
    return result


def list_latest_items(
    page_size: int = 20,
    page_token: Optional[str] = None,
    with_permission: Optional[bool] = None,
    with_link: Optional[bool] = None,
    include_exts: Optional[str] = None,
    exclude_exts: Optional[str] = None,
    include_creators: Optional[str] = None,
    exclude_creators: Optional[str] = None,
) -> dict:
    result = _call(
        "drive",
        "list-latest-items",
        _payload(
            page_size=page_size,
            page_token=page_token,
            with_permission=with_permission,
            with_link=with_link,
            include_exts=include_exts,
            exclude_exts=exclude_exts,
            include_creators=include_creators,
            exclude_creators=exclude_creators,
        ),
    )
    if result["success"] and result.get("data"):
        result["data"] = _items(result["data"], latest=True)
        result["message"] = (
            f"获取到 {len((result['data'] or {}).get('items') or [])} 条最近记录"
        )
    return result


def search_files(
    type: str = "all",
    page_size: int = 20,
    keyword: Optional[str] = None,
    page_token: Optional[str] = None,
    file_type: Optional[str] = None,
    file_exts: Optional[Any] = None,
    drive_ids: Optional[Any] = None,
    parent_ids: Optional[Any] = None,
    creator_ids: Optional[Any] = None,
    time_type: Optional[str] = None,
    start_time: Optional[int] = None,
    end_time: Optional[int] = None,
    with_permission: Optional[bool] = None,
    with_link: Optional[bool] = None,
    with_total: Optional[bool] = None,
    order: Optional[str] = None,
    order_by: Optional[str] = None,
    scope: Optional[Any] = None,
) -> dict:
    result = _call(
        "drive",
        "search-files",
        _payload(
            type=type,
            page_size=page_size,
            keyword=keyword,
            page_token=page_token,
            file_type=file_type,
            file_exts=file_exts,
            drive_ids=drive_ids,
            parent_ids=parent_ids,
            creator_ids=creator_ids,
            time_type=time_type,
            start_time=start_time,
            end_time=end_time,
            with_permission=with_permission,
            with_link=with_link,
            with_total=with_total,
            order=order,
            order_by=order_by,
            scope=scope,
        ),
    )
    if result["success"]:
        result["data"] = _items(result["data"])
        result["message"] = (
            f"搜索到 {len((result['data'] or {}).get('items') or [])} 个结果"
        )
    return result


def rename_file(file_id: str, dst_name: str, drive_id: Optional[str] = None) -> dict:
    return _call(
        "drive",
        "rename-file",
        _payload(file_id=file_id, dst_name=dst_name, drive_id=drive_id),
        message=f"已重命名为 {dst_name}",
    )


def copy_file(
    file_id: str,
    dst_parent_id: str,
    dst_drive_id: Optional[str] = None,
    drive_id: Optional[str] = None,
) -> dict:
    """复制文件到指定目录。

    ``dst_parent_id`` 为必填，``dst_drive_id`` 放到它之后并给默认值：原先
    ``dst_drive_id`` 虽标注 ``Optional`` 却无默认值，仍是必填位置参数，省略即
    ``TypeError``。现省略时由上游按 ``dst_parent_id`` 解析；``dst_parent_id="0"``
    为盘根、上游无法推断盘，由 CLI 层先校验拒绝。
    """
    return _call(
        "drive",
        "copy-file",
        _payload(
            file_id=file_id,
            dst_drive_id=dst_drive_id,
            dst_parent_id=dst_parent_id,
            drive_id=drive_id,
        ),
        message="文件复制成功",
    )


def save_as_file(
    file_id: str,
    dst_drive_id: str,
    dst_parent_id: str,
    drive_id: Optional[str] = None,
    name: Optional[str] = None,
    on_name_conflict: Optional[str] = None,
) -> dict:
    return _call(
        "drive",
        "save-as-file",
        _payload(
            file_id=file_id,
            dst_drive_id=dst_drive_id,
            dst_parent_id=dst_parent_id,
            drive_id=drive_id,
            name=name,
            on_name_conflict=on_name_conflict,
        ),
        message="另存为成功",
    )


def list_my_files(
    page_size: int = 50,
    page_token: Optional[str] = None,
) -> dict:
    """浏览我的云文档根目录。根目录不要用 list-files + parent_id="0"。"""
    result = _call(
        "drive",
        "list-my-files",
        _payload(page_size=page_size, page_token=page_token),
    )
    if result["success"] and result.get("data"):
        result["data"] = _items(result["data"])
        result["message"] = (
            f"获取到 {len((result['data'] or {}).get('items') or [])} 个文件"
        )
    return result


def list_deleted_files(
    page_size: int = 20,
    page_token: Optional[str] = None,
) -> dict:
    """获取回收站文件列表。items[].file_id 用于 restore_deleted_file 的 file_id，
    勿与 get_file_info 的 id 混用。"""
    result = _call(
        "drive",
        "list-deleted-files",
        _payload(page_size=page_size, page_token=page_token),
    )
    if result["success"] and result.get("data"):
        result["data"] = _items(result["data"])
        result["message"] = (
            f"获取到 {len((result['data'] or {}).get('items') or [])} 条回收站记录"
        )
    return result


def restore_deleted_file(file_id: str) -> dict:
    """将回收站文件还原到删除前的位置。file_id 须取自 list-deleted-files 的 items[].file_id。"""
    return _call(
        "drive",
        "restore-deleted-file",
        _payload(file_id=file_id),
        message="文件已还原到删除前的位置",
    )


_ATTACHMENT_CLI_MARKERS = (
    "unknown tool",
    "unknown action",
    "unknown command",
    "unknown flag",
    "unexpected argument",
    "invalid argument",
    "accepts ",
)
_ATTACHMENT_CLI_HINT = (
    "当前 kdocs-cli 可能不支持附件命令或参数格式，"
    "请使用支持 drive download-attachment 的版本"
)


def _attachment_cli_hint(
    error: Optional[BaseException], diagnostics: dict
) -> Optional[str]:
    """旧/不兼容 kdocs-cli 缺少附件命令时的可读提示。"""
    text = f"{error or ''} {diagnostics.get('upstream_message') or ''}".lower()
    if diagnostics.get("exit_code") == 2 or any(
        marker in text for marker in _ATTACHMENT_CLI_MARKERS
    ):
        return _ATTACHMENT_CLI_HINT
    return None


# 客户端保护值：避免异常大文件占满工作区。按目标宿主容量和产品上限调整。
_ATTACHMENT_MAX_BYTES = 100 * 1024 * 1024
_ATTACHMENT_CHUNK_BYTES = 64 * 1024


class _AttachmentLimitError(ValueError):
    """附件实际读取量超过客户端保护上限。"""


def _attachment_size(value: Any) -> Optional[int]:
    try:
        size = int(value)
    except (TypeError, ValueError):
        return None
    return size if size >= 0 else None


def _save_attachment_bytes(
    url: str,
    file_name: str,
    save_dir: str,
    expected_size: Any = None,
) -> dict:
    """流式下载附件并落盘。

    来源契约：``drive download-attachment`` 返回的 ``download_url`` 在有效期
    内可直接下载，与 ``drive download-file`` 的登录型地址契约不同。有 SID 时
    沿用 ``sid_download_response(url, stream=True)`` 的 Cookie 域限定下载；
    仅 KSID（或无 SID）时使用无凭证的 ``download_response(url, stream=True)``。
    先用上游申报的 size 做预检，再以 2xx + 流式字节数二次限量；``xb`` 独占
    创建防止并发同名覆盖。超限、流中断或写入异常时删除本次创建的文件。
    """
    if not save_dir:
        raise ValueError("save_dir 不能为空")
    limit = _ATTACHMENT_MAX_BYTES
    declared = _attachment_size(expected_size)
    if declared is not None and declared > limit:
        raise ValueError(
            f"附件大小 {declared} 字节超过客户端保护上限 {limit} 字节，未发起下载"
        )

    target_dir = resolve_workspace_path(save_dir)
    os.makedirs(target_dir, exist_ok=True)
    try:
        sid = _resolve_sid_optional()
        if sid:
            response = sid_download_response(url, sid=sid, stream=True)
        else:
            response = download_response(url, stream=True)
    except Exception as e:
        # 异常原文可能带完整 URL（含 token），只回传类型。
        raise UpstreamRuntimeError(
            type(e).__name__, {"stage": "attachment transport"}
        ) from None

    try:
        if not 200 <= response.status_code < 300:
            raise UpstreamRuntimeError(
                f"下载附件内容失败: HTTP {response.status_code}",
                {
                    "stage": "attachment storage",
                    "http_status": response.status_code,
                    "request_id": request_id_from_headers(response.headers),
                },
            )
        declared_header = _attachment_size(response.headers.get("content-length"))
        if declared_header is not None and declared_header > limit:
            raise ValueError(
                f"附件大小 {declared_header} 字节超过客户端保护上限 {limit} 字节，未写入"
            )

        name = safe_local_filename(
            file_name or "attachment.bin", fallback="attachment.bin"
        )
        save_path = safe_join_dir(target_dir, name)
        os.makedirs(os.path.dirname(save_path) or target_dir, exist_ok=True)
        try:
            handle = open(save_path, "xb")
        except FileExistsError:
            raise ValueError(f"目标文件已存在，拒绝覆盖: {save_path}") from None

        written = 0
        try:
            with handle:
                for chunk in response.iter_content(
                    chunk_size=_ATTACHMENT_CHUNK_BYTES
                ):
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > limit:
                        raise _AttachmentLimitError(
                            f"附件实际大小超过客户端保护上限 {limit} 字节，已中止"
                        )
                    handle.write(chunk)
        except _AttachmentLimitError:
            try:
                os.remove(save_path)
            except OSError:
                pass
            raise
        except Exception as e:
            try:
                os.remove(save_path)
            except OSError:
                pass
            raise UpstreamRuntimeError(
                type(e).__name__, {"stage": "attachment transport"}
            ) from None
    finally:
        try:
            response.close()
        except Exception:
            pass

    return {"file_path": save_path, "name": name, "size": written}


def download_attachment(
    attachment_id: str,
    *,
    file_id: Optional[str] = None,
    link_id: Optional[str] = None,
    url: Optional[str] = None,
    save_dir: Optional[str] = None,
) -> dict:
    """获取文档内附件的下载信息，可选保存到本地。

    attachment_id 是文档内附件资源 ID（WPSDocument.wpsDocumentId /
    picture.sourceKey / cover.sourceKey），不是文件 file_id。
    file_id / link_id / url 必须且只能传一个非空值，用于定位附件所属文档。
    """
    attachment_id = str(attachment_id or "").strip()
    if not attachment_id:
        raise ValueError("attachment_id 不能为空")

    locators = {
        "file_id": str(file_id or "").strip(),
        "link_id": str(link_id or "").strip(),
        "url": str(url or "").strip(),
    }
    selected = [key for key, value in locators.items() if value]
    if len(selected) != 1:
        raise ValueError("必须且只能提供 file_id / link_id / url 之一（非空）")
    payload = {selected[0]: locators[selected[0]], "attachment_id": attachment_id}

    try:
        result = _call("drive", "download-attachment", payload)
    except UpstreamRuntimeError as e:
        diagnostics = getattr(e, "diagnostics", None) or {}
        hint = _attachment_cli_hint(e, diagnostics)
        if hint:
            raise UpstreamRuntimeError(f"{e}（{hint}）", diagnostics) from None
        raise

    if not result.get("success"):
        message = str(result.get("error") or "")
        if any(marker in message.lower() for marker in _ATTACHMENT_CLI_MARKERS):
            result["error"] = f"{message}（{_ATTACHMENT_CLI_HINT}）"
        data = result.get("data")
        if isinstance(data, dict):
            result["data"] = {
                key: value
                for key, value in data.items()
                if key not in ("url", "download_url")
            }
        return result

    data = result.get("data")
    if not isinstance(data, dict):
        return _failure("附件响应格式错误", None)
    download_url = str(data.get("download_url") or data.get("url") or "").strip()
    if not download_url:
        return _failure("附件响应缺少 download_url", None)

    normalized: dict = {
        "attachment_id": data.get("attachment_id") or attachment_id,
        "download_url": download_url,
    }
    name = data.get("name") or data.get("filename")
    if name:
        normalized["name"] = name
    size = data.get("size")
    if size is not None:
        normalized["size"] = size

    if save_dir:
        try:
            saved = _save_attachment_bytes(
                download_url,
                normalized.get("name") or attachment_id,
                save_dir,
                normalized.get("size"),
            )
        except Exception as e:
            data_without_url = {
                key: value
                for key, value in normalized.items()
                if key != "download_url"
            }
            failure = _failure(
                f"已获取附件下载信息，但保存失败: {e}",
                data_without_url,
            )
            attach_diagnostics(failure, getattr(e, "diagnostics", None))
            return failure
        normalized.pop("download_url", None)
        normalized["file_path"] = saved["file_path"]
        normalized["name"] = saved["name"]
        normalized["size"] = saved["size"]

    result["data"] = normalized
    if save_dir:
        result["message"] = f"附件已保存: {normalized['file_path']}"
    elif normalized.get("name"):
        result["message"] = f"获取附件下载信息成功: {normalized['name']}；下载地址有时效"
    else:
        result["message"] = "获取附件下载信息成功；下载地址有时效"
    return result


def call_tool(service: str, action: str, **kwargs: Any) -> dict:
    """内部入口：本文件 ap / dbsheet 段调用 CLI 并归一化返回（非对外工具面）。"""
    return _call(service, action, _payload(**kwargs))


# --- drive：上传/下载/文件夹等（原「drive 扩展」）---


def _format_size(size_bytes: Any) -> str:
    try:
        n = int(size_bytes)
    except (TypeError, ValueError):
        return str(size_bytes) if size_bytes else "0 B"
    if n < 0:
        return "0 B"
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.2f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / (1024 * 1024):.2f} MB"
    return f"{n / (1024 * 1024 * 1024):.2f} GB"


def _reshape_file_info(raw: dict) -> dict:
    """把 CLI get-file-info 的返回整形为旧 kdocs.get_file_info 风格。"""
    from kdocs import _append_link_params

    file_id = raw.get("id") or raw.get("file_id") or raw.get("link_id") or ""
    name = raw.get("name") or ""
    result: dict[str, Any] = {
        "file_id": str(file_id),
        "drive_id": raw.get("drive_id") or "",
        "name": name,
        "link_url": _append_link_params(str(raw.get("link_url") or ""), name),
        "size": _format_size(raw.get("size", 0)),
        "ctime": _time(raw.get("ctime")),
    }
    created_by = raw.get("created_by")
    if isinstance(created_by, dict):
        result["created_by"] = {
            "id": created_by.get("id", ""),
            "name": created_by.get("name", ""),
        }
    return result


def get_file_info(file_id: str) -> dict:
    result = _call("drive", "get-file-info", _payload(file_id=file_id))
    if result["success"] and isinstance(result.get("data"), dict):
        result["data"] = _reshape_file_info(result["data"])
        result["message"] = f"成功获取文件信息: {result['data'].get('name', '')}"
    return result


def create_folder(
    folder_name: str, parent_id: str = "0", drive_id: Optional[str] = None
) -> dict:
    result = _call(
        "drive",
        "create-folder",
        _payload(name=folder_name, parent_id=parent_id, drive_id=drive_id),
    )
    if result["success"] and isinstance(result.get("data"), dict):
        folder_id = str(
            result["data"].get("id")
            or result["data"].get("file_id")
            or ""
        )
        result["data"] = folder_id
        result["message"] = (
            f"文件夹「{folder_name}」创建成功，file_id: {folder_id}"
        )
    return result


def find_folder_by_path(
    folder_path: str, drive_id: Optional[str] = None
) -> str:
    result = _call(
        "drive",
        "search-folders",
        _payload(path=folder_path, drive_id=drive_id),
    )
    if not result["success"]:
        raise ValueError(result.get("error") or "search-folders 失败")
    items = (result.get("data") or {}).get("items") or []
    if not items:
        raise ValueError(f"未找到文件夹「{folder_path}」")
    # 精确 path 匹配
    for item in items:
        item_path = (item.get("path") or "").rstrip("/")
        if item_path.endswith("/" + folder_path) or item_path == folder_path:
            return str(item["id"])
    return str(items[0]["id"])


def move_file(
    file_id: str,
    dst_parent_id: str,
    dst_drive_id: Optional[str] = None,
) -> dict:
    result = _call(
        "drive",
        "move-file",
        _payload(
            file_ids=[file_id],
            dst_parent_id=dst_parent_id,
            dst_drive_id=dst_drive_id,
        ),
        message=f"文件已移动到文件夹 {dst_parent_id}",
    )
    # CLI 批量移动常只返回 task_ids；对外契约仍给文件信息（与旧 HTTP 一致）
    if result.get("success"):
        info = get_file_info(file_id)
        if info.get("success") and isinstance(info.get("data"), dict):
            result = dict(result)
            result["data"] = info["data"]
            result["message"] = f"文件已移动到文件夹 {dst_parent_id}"
    return result


def _is_unknown_cli_action(raw: dict) -> bool:
    """kdocs-cli 对未知 action 常返回 code=0 + message 含 unknown action（非业务失败）。"""
    text = str(raw.get("message") or raw.get("msg") or raw.get("error") or "").lower()
    return "unknown action" in text


def _normalize_delete_success_data(data: Any) -> Any:
    """旧版 kdocs-cli（如 2.7.1）delete 成功 stdout 常剩 ``{code, msg}``，对外契约为 ``{}``。"""
    if data is None:
        return {}
    if not isinstance(data, dict):
        return data
    if not data:
        return {}
    allowed = frozenset({"code", "msg", "message", "errno"})
    extra = [key for key in data if key not in allowed]
    if extra:
        return data
    code = data.get("code", data.get("errno"))
    if code in (None, 0, "0"):
        return {}
    return data


def delete_file(file_id: str, drive_id: Optional[str] = None) -> dict:
    """删除文件：仅 CLI ``drive delete-file``（无 HTTP 回退）。"""
    payload = _payload(file_id=file_id, drive_id=drive_id)
    raw, returncode, stderr = _run_kdocs_cli("drive", "delete-file", payload)
    if _is_unknown_cli_action(raw):
        return {
            "success": False,
            "error": (
                "当前 kdocs-cli / SkillHub 未接入 drive delete-file；"
                "请升级 CLI 后重试（已取消 HTTP 回退）"
            ),
        }
    result = normalize_response(raw, returncode=returncode, stderr=stderr)
    if result["success"]:
        result["data"] = _normalize_delete_success_data(result.get("data"))
        result["message"] = (
            result.get("message")
            or f"文件已移入回收站: {file_id}（可用 restore-deleted-file 找回）"
        )
    return result


def upload_file(
    file_path: str,
    folder_id: Optional[str] = None,
    location: Optional[str] = None,
) -> dict:
    import base64

    from wps_http import resolve_workspace_path

    try:
        safe_path = resolve_workspace_path(file_path, must_exist=True)
    except (OSError, ValueError) as exc:
        return {"success": False, "error": str(exc)}

    if folder_id is not None and folder_id != "":
        pid = str(folder_id)
    else:
        from kdocs import _resolve_target_folder

        pid = _resolve_target_folder(folder_id=folder_id, location=location)
    ext = os.path.splitext(safe_path)[1].lower()
    base_name = os.path.splitext(os.path.basename(safe_path))[0]

    if ext == ".md":
        # .md → create-empty-file otl + otl insert-content
        create_r = _call(
            "drive",
            "create-empty-file",
            _payload(
                name=base_name,
                file_extension="otl",
                parent_id=pid,
            ),
        )
        if not create_r["success"]:
            return create_r
        new_data = create_r["data"] or {}
        new_file_id = new_data.get("id") or new_data.get("file_id") or ""
        md_content = Path(safe_path).read_text(encoding="utf-8")
        if md_content.strip():
            _call(
                "otl",
                "insert-content",
                _payload(
                    file_id=new_file_id,
                    content=md_content,
                    format="markdown",
                    mode="append",
                ),
            )
        return {
            "success": True,
            "data": _reshape_file_info(new_data),
            "message": f"上传成功，云文档文件名为: {base_name}.otl",
        }

    # 其它文件：base64 → drive upload-new-file
    with open(safe_path, "rb") as f:
        content_b64 = base64.b64encode(f.read()).decode("ascii")
    cloud_name = os.path.basename(safe_path)
    result = _call(
        "drive",
        "upload-new-file",
        _payload(
            name=cloud_name,
            content_base64=content_b64,
            parent_id=pid,
        ),
        # 大文件上传：旧实现 PUT 上限 60s，这里给足余量避免 body 较大时踩线
        timeout=180,
    )
    if result["success"] and isinstance(result.get("data"), dict):
        result["data"] = _reshape_file_info(result["data"])
        link_url = result["data"].get("link_url", "")
        result["message"] = f"上传成功，云文档文件名为: {cloud_name}，链接为: {link_url}"
    return result


def _download_drive_file_bytes(url: str, *, auth: bool) -> bytes:
    """下载 CLI 返回的 Drive 地址；传输失败只保留类型/阶段，避免回显临时 URL。"""

    def transport_error(exc: Exception) -> UpstreamRuntimeError:
        # requests/传输异常原文可能带临时 URL；本地缺凭证、出站校验的
        # ValueError 文案安全，保留可读提示。
        if isinstance(exc, ValueError) and not isinstance(
            exc, requests.exceptions.RequestException
        ):
            message = str(exc)
        else:
            message = type(exc).__name__
        return UpstreamRuntimeError(message, {"stage": "download transport"})

    try:
        response = download_response(url, auth=auth)
    except Exception as exc:
        raise transport_error(exc) from None
    try:
        if not 200 <= response.status_code < 300:
            raise UpstreamRuntimeError(
                f"HTTP {response.status_code}",
                {
                    "stage": "download storage",
                    "http_status": response.status_code,
                    "request_id": request_id_from_headers(response.headers),
                },
            )
        try:
            return response.content
        except Exception as exc:
            raise transport_error(exc) from None
    finally:
        try:
            response.close()
        except Exception:
            pass


def download_file(file_id: str, save_dir: Optional[str] = None) -> dict:
    from wps_http import resolve_workspace_path, _primary_workspace

    info_r = get_file_info(file_id)
    if not info_r["success"]:
        return info_r
    file_info = info_r["data"]
    name = file_info.get("name") or file_id
    ext = os.path.splitext(name)[1].lower()

    if ext == ".otl":
        return {
            "success": False,
            "error": "智能文档（.otl）请使用 AP 模块的 ap.download_otl(file_id) 进行下载",
        }

    save_dir_resolved = resolve_workspace_path(save_dir or _primary_workspace())
    os.makedirs(save_dir_resolved, exist_ok=True)
    from wps_http import safe_local_filename, safe_join_dir

    # 二进制 / .ksheet：统一 drive download-file（.ksheet 由 SkillHub 内部导出 xlsx）
    # CLI 契约：wps.cn / kdocs.cn 下载地址需登录；独立对象存储签名地址无凭证 GET。
    dl_result = _call("drive", "download-file", _payload(file_id=file_id), timeout=120)
    if not dl_result["success"]:
        return dl_result
    data = dl_result.get("data") or {}
    url = (data.get("url") or "").strip()
    if not url:
        return {"success": False, "error": "获取下载地址失败：响应中无 url 字段"}
    auth = download_requires_login(url)

    if ext == ".ksheet":
        xlsx_name = os.path.splitext(name)[0] + ".xlsx"
        safe_name = safe_local_filename(xlsx_name, fallback=f"{file_id}.xlsx")
        save_path = safe_join_dir(save_dir_resolved, safe_name)
        try:
            content = _download_drive_file_bytes(url, auth=auth)
        except UpstreamRuntimeError as e:
            return _failure(
                f"下载导出文件失败: {e}",
                None,
                diagnostics=getattr(e, "diagnostics", None),
            )
        with open(save_path, "wb") as f:
            f.write(content)
        out = dict(file_info)
        out["name"] = os.path.basename(save_path)
        out["file_path"] = save_path
        out["size"] = len(content)
        out["strategy"] = "ksheet_export"
        return {
            "success": True,
            "data": out,
            "message": f"导出成功，保存路径为: {save_path}",
        }

    safe_name = safe_local_filename(name, fallback=str(file_id))
    save_path = safe_join_dir(save_dir_resolved, safe_name)
    try:
        content = _download_drive_file_bytes(url, auth=auth)
    except UpstreamRuntimeError as e:
        return _failure(
            f"下载失败: {e}",
            None,
            diagnostics=getattr(e, "diagnostics", None),
        )
    with open(save_path, "wb") as f:
        f.write(content)
    return {
        "success": True,
        "data": file_info,
        "message": f"下载成功，保存路径为: {save_path}",
    }


def upload_mindmap(
    file_path: Optional[str] = None,
    name: Optional[str] = None,
    *,
    mermaid: Optional[str] = None,
    parent_id: Optional[str] = None,
    drive_id: Optional[str] = None,
) -> dict:
    """drive 域入口：仅 CLI ``drive upload-mindmap``（无 processon HTTP 回退）。

    与旧 MMClient 一致：未显式传 ``parent_id`` 时解析当前会话目录并交给 CLI 移动。
    """
    import base64

    from kdocs import _resolve_target_folder

    payload: dict[str, Any] = {}
    safe_path: Optional[str] = None
    if mermaid is not None:
        payload["mermaid"] = mermaid
    elif file_path is not None:
        from wps_http import resolve_workspace_path

        try:
            safe_path = resolve_workspace_path(file_path, must_exist=True)
        except (OSError, ValueError) as exc:
            return {"success": False, "error": str(exc)}
        with open(safe_path, "rb") as f:
            payload["content_base64"] = base64.b64encode(f.read()).decode("ascii")
    else:
        return {"success": False, "error": "必须且只能提供 file_path 或 mermaid"}

    if name is not None:
        payload["name"] = name
    elif safe_path is not None:
        # 旧体验：默认用源文件名（服务端规范为 .pof）；兼作 .xmind 扩展名 hint
        payload["name"] = os.path.basename(safe_path)

    # 旧 MMClient：创建后 move 到 _resolve_target_folder()；现由 CLI parent_id 一次完成
    if parent_id is None:
        try:
            parent_id = _resolve_target_folder()
        except Exception as exc:
            return {"success": False, "error": f"解析会话目录失败: {exc}"}
    payload["parent_id"] = parent_id
    if drive_id is not None:
        payload["drive_id"] = drive_id

    raw, returncode, stderr = _run_kdocs_cli(
        "drive", "upload-mindmap", payload, timeout=180
    )
    blob = json.dumps(raw, ensure_ascii=False)
    if _is_unknown_cli_action(raw) or "tool not found" in blob.lower():
        return {
            "success": False,
            "error": (
                "当前 kdocs-cli / SkillHub 未接入 drive upload-mindmap；"
                "请升级 CLI 后重试（已取消 processon HTTP 回退）"
            ),
        }
    result = normalize_response(raw, returncode=returncode, stderr=stderr)
    # 创建成功但移到会话目录失败：ein FailWithData → success:false 且 data 仍含 file_id。
    # 与旧 error_type=partial_success 等价语义；SKILL 要求先 get-file-info、禁止重试创建。
    if (
        not result.get("success")
        and isinstance(result.get("data"), dict)
        and (result["data"].get("file_id") or result["data"].get("id"))
    ):
        result = dict(result)
        result["error_type"] = "partial_success"
    return result


def _main(argv: list[str]) -> int:
    if argv != ["--print-cli-path"]:
        print("用法: kdocs_bridge.py --print-cli-path", file=sys.stderr)
        return 2
    try:
        print(_ensure_kdocs_cli())
    except (RuntimeError, OSError) as e:
        print(f"kdocs-cli 解析失败: {e}", file=sys.stderr)
        return 1
    return 0


# =============================================================================
# 2. AP / OTL — 智能文档（create_doc / block_* / convert / download_otl / …）
#    原 ap/scripts/ap.py；主路径经 _call → kdocs-cli otl.*
# =============================================================================

from kdocs import _append_link_params, _resolve_target_folder


def _unwrap_otl_data(data: Any) -> Any:
    """CLI otl 写/读操作体归一：剥 ``{result, detail}``，并兼容旧 CLI 平铺 ``blockId`` 等字段。

    新版 stdout 经剥壳后多为 ``{result:{...}, subType}``；2.7.1 ``call`` 路径可能只留平铺块结果，
    此处统一收成 wps-docs 对外契约，避免 Agent/脚本按 ``data.result`` 取字段时在低版本 CLI 上失效。
    """
    if not isinstance(data, dict):
        return data
    if "detail" in data and data.get("result") in (None, "ok", "OK", 0, "0"):
        detail = data.get("detail")
        if isinstance(detail, dict) and (
            "subType" in detail or "result" in detail or "blocks" in detail
        ):
            data = detail
        elif detail is not None:
            data = detail if isinstance(detail, dict) else data
    if not isinstance(data, dict):
        return data
    inner = data.get("result")
    if isinstance(inner, dict) and any(
        key in inner for key in ("blockId", "blocks", "relations", "version")
    ):
        return {
            "result": inner,
            "subType": str(data.get("subType") or ""),
        }
    body: dict[str, Any] = {}
    for key in ("blockId", "blocks", "relations", "version"):
        if key in data:
            body[key] = data[key]
    if body:
        return {
            "result": body,
            "subType": str(data.get("subType") or ""),
        }
    return data


# ──────────────────────────────────────────────────────────────────────────────
# 工具函数
# ──────────────────────────────────────────────────────────────────────────────


def _ap_make_result(success: bool, data: Any = None, message: str = "", error: str = "") -> dict:
    r: dict = {"success": success}
    if data is not None:
        r["data"] = data
    if message:
        r["message"] = message
    if error:
        r["error"] = error
    return r


def _render_size(width: int, height: int, max_size: int = 360) -> int:
    """
    等比缩放到 max_size 内，返回渲染宽度 renderWidth。
    """
    if width <= 0 or height <= 0:
        return max_size
    if width >= height:
        return min(width, max_size)
    return round(width * min(height, max_size) / height)


# WPS attachment/upload/address 要求 name 含合法图片后缀，否则 403 file upload not allowed
_IMAGE_NAME_EXTS = frozenset({
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".ico", ".tif", ".tiff",
})
_CONTENT_TYPE_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "image/x-icon": ".ico",
    "image/vnd.microsoft.icon": ".ico",
    "image/tiff": ".tiff",
}


def _ensure_image_file_name(file_name: str, content_type: Optional[str]) -> str:
    """
    确保上传用的 name 带合法图片后缀。
    无后缀 URL（如 Unsplash photo-xxx）或非法后缀（如 a.b）都会触发服务端 403。
    """
    base = os.path.basename(file_name or "") or "image"
    stem, ext = os.path.splitext(base)
    if ext.lower() in _IMAGE_NAME_EXTS:
        return base

    ct = (content_type or "").split(";")[0].strip().lower()
    guessed = _CONTENT_TYPE_EXT.get(ct)
    if not guessed:
        raw = mimetypes.guess_extension(ct) or ".png"
        if raw == ".jpe":
            raw = ".jpg"
        guessed = raw if raw.lower() in _IMAGE_NAME_EXTS else ".png"

    stem = stem or "image"
    return stem + guessed


# 服务端 upload-attachment 的 extra_info 常常不回尺寸，picture 块 attr=width 为 0
# 会被直接判为非法（`invalid attrs: type=picture, attr=width, value=0`）。
# 因此在客户端侧兜底：从图片字节里解析真实宽高，拿不到时按常见默认值兜底，
# 保证插入时 width/height 永远 > 0。
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_DEFAULT_IMAGE_SIZE = (480, 360)


def _png_size(data: bytes) -> Optional[tuple]:
    """PNG：IHDR 固定在第 8~24 字节，宽高为大端 4 字节。"""
    if len(data) < 24 or not data.startswith(_PNG_SIGNATURE):
        return None
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _gif_size(data: bytes) -> Optional[tuple]:
    """GIF：逻辑屏宽高位于第 6~10 字节，小端 2 字节。"""
    if len(data) < 10 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return None
    width, height = struct.unpack("<HH", data[6:10])
    return width, height


def _jpeg_size(data: bytes) -> Optional[tuple]:
    """JPEG：遍历段找 SOF0/1/2，段内先 1 字节精度再高/宽各 2 字节（大端）。"""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    total = len(data)
    pos = 2
    while pos + 4 <= total:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        # 填充字节 0xFF 与无长度段的标记跳过
        if marker in (0xFF, 0x01) or 0xD0 <= marker <= 0xD9:
            pos += 2
            continue
        if pos + 4 > total:
            return None
        seg_len = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if seg_len < 2:
            return None
        # SOF0..SOF15，排除 DHT(C4)/JPG(C8)/DAC(CC)
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            body = pos + 4
            if body + 5 > total:
                return None
            height, width = struct.unpack(">HH", data[body + 1:body + 5])
            return width, height
        pos += 2 + seg_len
    return None


def _webp_size(data: bytes) -> Optional[tuple]:
    """WEBP：分 VP8 / VP8L / VP8X 三种载荷，宽高编码方式各不相同。"""
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    chunk = data[12:16]
    if chunk == b"VP8 ":
        # 有损：帧头 skip 3 字节起始码 + 显式宽高（低 14 位有效）
        if len(data) < 30:
            return None
        width, height = struct.unpack("<HH", data[26:30])
        return width & 0x3FFF, height & 0x3FFF
    if chunk == b"VP8L":
        # 无损：1 字节签名后 4 字节内按 14 位打包
        if len(data) < 25:
            return None
        bits = struct.unpack("<I", data[21:25])[0]
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":
        # 扩展：画布宽高各 3 字节小端，存的是「实际值 - 1」
        if len(data) < 30:
            return None
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        return width, height
    return None


def _bmp_size(data: bytes) -> Optional[tuple]:
    """BMP：DIB 头里是有符号 4 字节宽高（高度为负表示自上而下）。"""
    if len(data) < 26 or data[:2] != b"BM":
        return None
    width, height = struct.unpack("<ii", data[18:26])
    return abs(width), abs(height)


_SVG_LENGTH_RE = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*(?:px)?\s*$", re.IGNORECASE)


def _svg_length(value: str) -> float:
    """解析 SVG 的 width/height 属性值（仅接受无单位或 px）。

    百分号、em 等相对单位无法在不计算视口的情况下换算成像素，直接视为未知。
    """
    match = _SVG_LENGTH_RE.match(value or "")
    return float(match.group(1)) if match else 0.0


def _svg_size(data: bytes) -> Optional[tuple]:
    """SVG：优先读 width/height 属性，缺失时退到 viewBox 的宽高。"""
    head = data[:4096].lstrip()
    if not head.startswith(b"<"):
        return None
    text = head.decode("utf-8", errors="ignore")
    if "<svg" not in text:
        return None
    try:
        root = ET.fromstring(text if text.rstrip().endswith(">") else text + "</svg>")
    except ET.ParseError:
        root = None
    if root is not None:
        width = _svg_length(root.get("width", ""))
        height = _svg_length(root.get("height", ""))
        if width > 0 and height > 0:
            return int(round(width)), int(round(height))
        view_box = root.get("viewBox") or root.get("viewbox") or ""
        parts = re.split(r"[\s,]+", view_box.strip())
        if len(parts) == 4:
            try:
                return int(round(float(parts[2]))), int(round(float(parts[3])))
            except ValueError:
                return None
        return None
    # 头部被截断导致 XML 不完整时，退到属性正则（仅取已完整读到的部分）。
    opener = text[:text.find(">") + 1] if ">" in text else text
    width_match = re.search(r'width\s*=\s*"([^"]+)"', opener)
    height_match = re.search(r'height\s*=\s*"([^"]+)"', opener)
    if width_match and height_match:
        width = _svg_length(width_match.group(1))
        height = _svg_length(height_match.group(1))
        if width > 0 and height > 0:
            return int(round(width)), int(round(height))
    return None


def _image_size(data: bytes) -> tuple:
    """从图片二进制解析原始宽高；无法识别时返回 (0, 0)。

    只做头部解析，不引入 Pillow 依赖（技能运行环境未必装了它）。
    """
    if not data:
        return 0, 0
    for probe in (_png_size, _gif_size, _jpeg_size, _webp_size, _bmp_size, _svg_size):
        try:
            size = probe(data)
        except (struct.error, ValueError):
            continue
        if size and size[0] > 0 and size[1] > 0:
            return int(size[0]), int(size[1])
    return 0, 0


def _positive_int(value: Any) -> int:
    """把可能是 float / 数字字符串的尺寸归一为正整数；非正值返回 0。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if number <= 0:
        return 0
    return int(number)


def _pick_image_size(*candidates: tuple) -> tuple:
    """按优先级取第一个宽高都为正的候选；都没命中时退到默认尺寸。

    服务端会以 ``attr=width, value=0`` 拒绝 picture 块，因此返回值恒为正数。
    """
    for width, height in candidates:
        w = _positive_int(width)
        h = _positive_int(height)
        if w and h:
            return w, h
    return _DEFAULT_IMAGE_SIZE


def _safe_image_size(width: Any, height: Any) -> tuple:
    """归一化图片宽高：给定值优先，取不到时退到默认值兜底。

    服务端拒绝 width=0 的 picture 块，因此这里绝不允许返回 0。
    """
    return _pick_image_size((width, height))


def _normalize_picture_attrs(attrs: dict, probe: Any = None) -> dict:
    """补齐 picture 块必填尺寸属性，避免 0 值被服务端判为非法。

    调用方（尤其模型手写块数组时）常只填 ``sourceKey``，或用上传结果里的 0
    尺寸回填。这里按以下顺序兜底：显式值 → ``probe`` 回调解析的尺寸 → 默认值；
    并在缺失 ``renderWidth`` 时按最终宽高算一次。
    """
    attrs = dict(attrs or {})
    width = _positive_int(attrs.get("width"))
    height = _positive_int(attrs.get("height"))
    if (not width or not height) and callable(probe):
        try:
            probed = probe() or (0, 0)
        except Exception:
            probed = (0, 0)
        width = width or _positive_int(probed[0])
        height = height or _positive_int(probed[1])
    if not width or not height:
        width, height = _safe_image_size(width, height)
    attrs["width"] = width
    attrs["height"] = height
    if _positive_int(attrs.get("renderWidth")) <= 0:
        attrs["renderWidth"] = _render_size(width, height)
    return attrs


def _inject_index(blocks: list) -> None:
    """
    为 content 数组中每个子块注入 index 字段，方便 AI 直接用索引定位块位置。
    """
    for block in blocks:
        content = block.get("content")
        if isinstance(content, list):
            for i, child in enumerate(content):
                child["index"] = i
                _inject_index([child])


def _find_block_content(blocks: list, block_id: str) -> Optional[list]:
    """在块树里按 block_id 找到目标父块的 content 数组；找不到返回 None。"""
    for blk in blocks:
        if not isinstance(blk, dict):
            continue
        if str(blk.get("id") or "") == block_id:
            content = blk.get("content")
            return content if isinstance(content, list) else []
        nested = blk.get("content")
        if isinstance(nested, list):
            found = _find_block_content(nested, block_id)
            if found is not None:
                return found
    return None


def _block_signature(block: Any) -> tuple:
    """块的结构签名（类型 + 文本 + 图片附件 ID），用于核对插入是否真的落盘。

    服务端会补全 id、index 等字段，因此不能直接整体比较；只取能代表内容的
    部分：``type``、块内文本、picture 的 ``sourceKey``，以及嵌套子块的签名。
    """
    if not isinstance(block, dict):
        return ("", "")
    btype = str(block.get("type") or "")
    attrs = block.get("attrs") if isinstance(block.get("attrs"), dict) else {}
    texts: list = []
    children: list = []
    content = block.get("content")
    if isinstance(content, list):
        for child in content:
            if isinstance(child, dict) and child.get("type") == "text":
                texts.append(str(child.get("content") or ""))
            elif isinstance(child, dict):
                children.append(_block_signature(child))
    signature = (
        btype,
        "".join(texts),
        str(attrs.get("sourceKey") or ""),
        tuple(children),
    )
    return signature


def _insert_verification_hint(verification: dict) -> str:
    """把核对结论转成处置建议：没有写入证据时只提示需要核对。"""
    if not verification.get("verified"):
        return (
            "；已尝试自动核对写入状态但未成功"
            f"（{verification.get('error') or '未知原因'}），请先 block-query 确认后再重试"
        )
    matched = verification.get("matched_blocks", 0)
    expected = verification.get("expected_blocks", 0)
    return (
        f"；已核对：目标窗口匹配 {matched}/{expected} 个块，"
        "无法确认是否为本次写入；请先核对目标块及相邻位置，再决定是否补写"
    )


def _extract_convert_result(data: Any) -> tuple[list, Any]:
    """从 convert 接口返回中提取块数组与附件绑定（attachments）。

    convert 的响应契约：
        blocks      = [{id, type, attrs: {...}}, ...]
        attachments = {block_id: [{"binding": "sourceKey", "uri": "https://..."}]}
    带图片时 picture 块的 attrs 只有占位的 sourceKey/width/height，真实图片地址在
    attachments 中按 block id 绑定（binding=sourceKey）。只取 blocks 会丢图，
    因此这里必须同时保留 attachments。
    """
    node: Any = data
    if isinstance(node, dict):
        for key in ("result", "data"):
            inner = node.get(key)
            if isinstance(inner, (dict, list)):
                node = inner
                break
    if isinstance(node, list):
        return node, None
    if isinstance(node, dict):
        blocks = node.get("blocks")
        if isinstance(blocks, list):
            return blocks, node.get("attachments")
    raise RuntimeError(f"convert 接口返回中未找到 blocks 数组: {type(data).__name__}")


def _bind_convert_attachments(blocks: list, attachments: Any) -> None:
    """把 convert 的 attachments 绑定注入 picture 块的 attrs.image_url。

    注入后即可复用 `_resolve_images_in_content` 走客户端上传链路并回填真实
    sourceKey/width/height/renderWidth。严格失败（而不是静默丢弃），避免插入
    缺 sourceKey 的无效 picture 块。
    """
    if not attachments or not isinstance(attachments, dict):
        return
    pending = {k: list(v) if isinstance(v, list) else v for k, v in attachments.items()}
    for blk in blocks:
        _bind_block_children([blk], pending)
    if any(v for v in pending.values()):
        orphans = {k: v for k, v in pending.items() if v}
        raise RuntimeError(f"convert 返回了未绑定到任何图片块的 attachments: {orphans}")


def _bind_block_children(blocks: list, pending: dict) -> None:
    """递归为 picture 块注入 attachments 绑定的 image_url，并消费 pending。"""
    for blk in blocks:
        if not isinstance(blk, dict):
            continue
        if blk.get("type") == "picture":
            bids = pending.get(blk.get("id"))
            if not bids:
                continue
            last_err = None
            for binding in bids:
                if not isinstance(binding, dict):
                    last_err = f"非对象绑定: {binding!r}"
                    continue
                if binding.get("binding") != "sourceKey":
                    last_err = f"不支持的 binding: {binding.get('binding')!r}（仅 sourceKey）"
                    continue
                uri = binding.get("uri")
                if not isinstance(uri, str) or not uri:
                    last_err = f"uri 非字符串或为空: {uri!r}"
                    continue
                attrs = dict(blk.get("attrs") or {})
                attrs["image_url"] = uri
                blk["attrs"] = attrs
                pending[blk.get("id")] = []
                last_err = None
                break
            if last_err is not None:
                raise RuntimeError(f"图片块 {blk.get('id')} 的附件绑定无效: {last_err}")
        nested = blk.get("content")
        if isinstance(nested, list):
            _bind_block_children(nested, pending)



# ──────────────────────────────────────────────────────────────────────────────
# OtlClient：智能文档操作客户端
# ──────────────────────────────────────────────────────────────────────────────


def _collect_attachment_refs(
    nodes: Any, out: list, parent_id: str = ""
) -> None:
    """递归收集块树里的附件资源引用（不访问网络）。"""
    if not isinstance(nodes, list):
        return
    for node in nodes:
        if not isinstance(node, dict):
            continue
        ntype = node.get("type")
        attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
        block_id = str(node.get("id") or parent_id or "")
        if ntype in ("picture", "processon", "linkView"):
            source_key = str(attrs.get("sourceKey") or "").strip()
            if source_key:
                out.append(
                    {
                        "attachment_id": source_key,
                        "kind": ntype,
                        "block_id": block_id,
                    }
                )
        elif ntype == "WPSDocument":
            # 只有 viewType=4（附件视图）的 wpsDocumentId 是附件资源 ID。
            if str(attrs.get("viewType")) == "4":
                document_id = str(attrs.get("wpsDocumentId") or "").strip()
                if document_id:
                    item = {
                        "attachment_id": document_id,
                        "kind": "document",
                        "block_id": block_id,
                    }
                    name = attrs.get("wpsDocumentName")
                    if name:
                        item["name"] = name
                    size = attrs.get("size")
                    if size is not None:
                        item["size"] = size
                    out.append(item)
        elif ntype == "doc":
            cover = attrs.get("cover") if isinstance(attrs.get("cover"), dict) else {}
            source_key = str(cover.get("sourceKey") or "").strip()
            if source_key:
                out.append(
                    {
                        "attachment_id": source_key,
                        "kind": "cover",
                        "block_id": block_id,
                    }
                )
        content = node.get("content")
        if isinstance(content, list):
            _collect_attachment_refs(content, out, block_id)


class OtlClient:
    """智能文档客户端：业务出网只经 kdocs-cli（无 core/execute / attachment HTTP）。"""

    def __init__(self):
        pass

    # ── 公开 API ──────────────────────────────────────────────────────────────

    def create_doc(
        self,
        name: str,
        title: Optional[str] = None,
        content: Optional[str] = None,
        parent_id: Optional[str] = None,
        drive_id: Optional[str] = None,
        location: Optional[str] = None,
    ) -> dict:
        """通过 CLI 创建智能文档：drive create-empty-file + otl insert-content + 图片处理。"""
        try:
            if not name.endswith(".otl"):
                name += ".otl"
            base_name = name[:-4]  # create-empty-file 的 name 不带后缀
            doc_title = title if title else name

            if parent_id is not None and parent_id != "":
                pid = str(parent_id)
            else:
                pid = _resolve_target_folder(folder_id=parent_id, location=location)

            create_r = _call(
                "drive", "create-empty-file",
                _payload(
                    name=base_name,
                    file_extension="otl",
                    parent_id=pid,
                    drive_id=drive_id,
                ),
            )
            if not create_r["success"]:
                return _ap_make_result(False, error=f"创建智能文档失败: {create_r.get('error', '未知错误')}")
            raw = create_r.get("data") or {}
            link_url = raw.get("link_url", "")
            file_id_for_cli = raw.get("id") or raw.get("file_id") or ""
            link_id = ""
            if link_url:
                parts = link_url.rstrip("/").split("/")
                if len(parts) >= 2 and parts[-2] == "l":
                    link_id = parts[-1]
            if not file_id_for_cli:
                file_id_for_cli = link_id

            md_full = content or ""
            insert_payload = _payload(
                file_id=file_id_for_cli,
                title=doc_title,
                format="markdown",
                mode="prepend",
            )
            insert_payload["content"] = md_full
            insert_r = _call("otl", "insert-content", insert_payload)
            if not insert_r["success"]:
                return _ap_make_result(
                    False,
                    error=f"写入文档内容失败: {insert_r.get('error', '未知错误')}",
                )

            image_upload_errors: list = []
            if content:
                image_urls = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", content)
                if image_urls:
                    q_result = self.block_query(file_id_for_cli)
                    if q_result.get("success"):
                        doc_data = q_result.get("data") or {}
                        picture_blocks = [
                            item
                            for item in ((doc_data.get("blocks") or [{}])[0]).get("content", [])
                            if item.get("type") == "picture"
                        ]
                        for idx, url in enumerate(image_urls):
                            up = self.upload_image(file_id_for_cli, url)
                            if not up.get("success"):
                                image_upload_errors.append(f"{url}: {up.get('error', '未知错误')}")
                                continue
                            if idx >= len(picture_blocks):
                                image_upload_errors.append(f"{url}: 文档中未找到对应 picture 占位块")
                                continue
                            up_data = up["data"]
                            pic = picture_blocks[idx]
                            attrs = dict(pic.get("attrs", {}))
                            attrs["sourceKey"] = up_data["attachment_id"]
                            attrs["width"] = up_data["width"]
                            attrs["height"] = up_data["height"]
                            attrs["renderWidth"] = up_data["renderWidth"]
                            self.block_update(file_id_for_cli, [
                                {
                                    "blockId": pic["id"],
                                    "operation": "update_attrs",
                                    "attrs": _normalize_picture_attrs(attrs),
                                }
                            ])

            link_url = _append_link_params(link_url, name)
            message = f"成功创建智能文档: {name}，链接: {link_url}"
            data = {
                "link_id": link_id,
                "name": name,
                "link_url": link_url,
            }
            if image_upload_errors:
                data["image_upload_errors"] = image_upload_errors
                preview = "; ".join(image_upload_errors[:3])
                more = f" 等共 {len(image_upload_errors)} 张" if len(image_upload_errors) > 3 else ""
                message += f"；但 {len(image_upload_errors)} 张图片未就绪: {preview}{more}"

            return _ap_make_result(True, data=data, message=message)
        except Exception as e:
            return _ap_make_result(False, error=f"创建智能文档失败: {str(e)}")

    def block_query(self, file_id: str) -> dict:
        """通过 CLI otl block-query 查询智能文档块结构。"""
        try:
            result = _call("otl", "block-query", _payload(file_id=file_id))
            if result["success"]:
                data = result.get("data") or {}
                if isinstance(data, dict) and "detail" in data:
                    inner = data["detail"].get("result") or data["detail"]
                    data = inner
                    result["data"] = data
                if isinstance(data, dict) and "blocks" in data:
                    _inject_index(data["blocks"])
                result["message"] = result.get("message") or "查询文档内容成功"
            return result
        except Exception as e:
            return _ap_make_result(False, error=f"查询文档内容失败: {e}")

    def list_attachments(self, file_id: str) -> dict:
        """列出智能文档块树中的附件和其他资源引用（只读块结构）。"""
        try:
            result = self.block_query(file_id)
            if not result.get("success"):
                return result
            data = result.get("data") or {}
            blocks = data.get("blocks") if isinstance(data, dict) else None
            if not isinstance(blocks, list):
                return _ap_make_result(False, error="block-query 响应缺少 blocks")

            refs: list = []
            _collect_attachment_refs(blocks, refs)
            by_id: dict = {}
            for ref in refs:
                by_id.setdefault(ref["attachment_id"], ref)
            attachments = list(by_id.values())
            return _ap_make_result(
                True,
                data={"attachments": attachments},
                message=(
                    f"发现 {len(attachments)} 个附件"
                    if attachments
                    else "文档内没有附件"
                ),
            )
        except Exception as e:
            return _ap_make_result(False, error=f"列举附件失败: {e}")

    def convert(
        self,
        file_id: str,
        content: str,
        format: str = "markdown",
    ) -> dict:
        """通过 CLI otl convert 将 Markdown/HTML 转换为块结构。"""
        try:
            fmt = (format or "markdown").strip().lower()
            if fmt not in ("markdown", "html"):
                return _ap_make_result(False, error=f"不支持的 format: {format}（仅 markdown / html）")
            result = _call("otl", "convert", {
                "file_id": file_id,
                "params": {"format": fmt, "content": content},
            })
            if result["success"]:
                data = result.get("data") or {}
                if isinstance(data, dict) and "detail" in data:
                    inner = data["detail"].get("result") or data["detail"]
                    data = inner
                blocks, attachments = _extract_convert_result(data)
                result["data"] = {"blocks": blocks, "attachments": attachments}
                result["message"] = result.get("message") or f"转换成功，共 {len(blocks)} 个块"
            return result
        except Exception as e:
            return _ap_make_result(False, error=f"转换失败: {e}")

    def _prepare_content_blocks(self, file_id: str, content: str, format: str = "markdown") -> dict:
        """把 Markdown/HTML 转成可直接插入的块（block-insert 的内部准备层）。"""
        try:
            converted = self.convert(file_id=file_id, content=content, format=format)
            if not converted.get("success"):
                return converted
            data = converted.get("data") or {}
            blocks = data.get("blocks") or []
            _bind_convert_attachments(blocks, data.get("attachments"))
            blocks = self._resolve_images_in_content(file_id, blocks)
            self._validate_picture_blocks(blocks)
            return _ap_make_result(True, data={"blocks": blocks}, message="准备内容块成功")
        except Exception as e:
            return _ap_make_result(False, error=f"准备内容块失败: {e}")

    def _resolve_images_in_content(self, file_id: str, content: list) -> list:
        """递归扫描块数组，picture 的 image_url 经 CLI upload_image 回填 sourceKey/宽高。

        已带 ``sourceKey`` 但没有有效尺寸的块（常见于调用方只传附件 ID）也要补齐：
        服务端会以 ``invalid attrs: type=picture, attr=width, value=0`` 拒绝插入。

        ``content`` 里可能夹着数组（``table`` 的 ``content`` 是 tableRow 数组，
        tableRow 的 ``content`` 又是 tableCell 数组），因此非 dict 元素按子数组
        继续递归，不能假定每层都是块对象。
        """
        resolved = []
        for blk in content:
            if isinstance(blk, list):
                resolved.append(self._resolve_images_in_content(file_id, blk))
                continue
            if not isinstance(blk, dict):
                resolved.append(blk)
                continue
            blk = dict(blk)
            if blk.get("type") == "picture":
                attrs = dict(blk.get("attrs") or {})
                image_url = attrs.get("image_url") or attrs.get("src") or attrs.get("url")
                if image_url and not attrs.get("sourceKey"):
                    up = self.upload_image(file_id, image_url)
                    if not up.get("success"):
                        raise RuntimeError(
                            f"图片上传失败 ({image_url}): {up.get('error', '未知错误')}"
                        )
                    up_data = up["data"]
                    attrs["sourceKey"] = up_data["attachment_id"]
                    attrs["width"] = up_data["width"]
                    attrs["height"] = up_data["height"]
                    attrs["renderWidth"] = up_data["renderWidth"]
                    for k in ("image_url", "src", "url"):
                        attrs.pop(k, None)
                    blk["attrs"] = _normalize_picture_attrs(attrs)
                else:
                    blk["attrs"] = _normalize_picture_attrs(
                        attrs,
                        probe=lambda a=attrs: self._probe_attachment_size(
                            file_id, str(a.get("sourceKey") or "")
                        ),
                    )
            elif isinstance(blk.get("content"), list):
                blk["content"] = self._resolve_images_in_content(file_id, blk["content"])
            resolved.append(blk)
        return resolved

    def _probe_attachment_size(self, file_id: str, source_key: str) -> tuple:
        """按 sourceKey 下载附件字节并解析宽高；任何失败都返回 ``(0, 0)``。

        仅在块缺尺寸时作为兜底调用，避免对每个图片都多打一次下载请求。
        """
        if not source_key:
            return 0, 0
        try:
            url_map = self._resolve_image_urls(file_id, [source_key])
        except Exception:
            return 0, 0
        url = url_map.get(source_key)
        if not url:
            return 0, 0
        return _image_size(self._probe_remote_image_bytes(url))

    @staticmethod
    def _validate_picture_blocks(content: list, path: str = "") -> None:
        """插入前校验：picture 块必须已有 sourceKey 且宽高为正。

        服务端会拒绝 ``attr=width, value=0`` 的 picture 块，本地先拦下比等
        服务端报错再让调用方猜要补什么字段更直接。同样要容忍中间层数组
        （``table`` → tableRow → tableCell）。
        """
        for i, blk in enumerate(content):
            cur = f"{path}[{i}]"
            if isinstance(blk, list):
                OtlClient._validate_picture_blocks(blk, path=cur)
                continue
            if not isinstance(blk, dict):
                continue
            if blk.get("type") == "picture":
                attrs = blk.get("attrs") or {}
                sk = attrs.get("sourceKey")
                if not sk:
                    raise ValueError(
                        f"第 {cur} 个块是图片但缺少 sourceKey，无法插入"
                        f"（请提供 attrs.image_url/src/url 或已有 sourceKey）"
                    )
                for field in ("width", "height"):
                    if _positive_int(attrs.get(field)) <= 0:
                        raise ValueError(
                            f"第 {cur} 个块的 {field} 非正数（{attrs.get(field)!r}），"
                            "服务端会以 invalid attrs 拒绝插入"
                        )
            nested = blk.get("content")
            if isinstance(nested, list):
                OtlClient._validate_picture_blocks(nested, path=f"{cur}.content")

    def block_insert(
        self,
        file_id: str,
        index: int,
        content: Any,
        block_id: str = "doc"
    ) -> dict:
        """通过 CLI otl block-insert 插入块内容。content 可为 str(Markdown) 或 list(块数组)。

        ``block.insert`` 非幂等：服务端可能已写入部分甚至全部内容后才报错。因此
        失败时本方法会自动做一次 ``block-query``，把观察到的窗口命中数放进
        ``data.verification``；没有写前快照时无法证明是本次写入，调用方需先核对
        目标块及相邻位置，再决定是否补写。
        """
        try:
            if isinstance(content, str):
                prepared = self._prepare_content_blocks(file_id, content)
                if not prepared.get("success"):
                    return prepared
                content = (prepared.get("data") or {}).get("blocks") or []
            content = self._resolve_images_in_content(file_id, content)
            self._validate_picture_blocks(content)
        except Exception as e:
            # 本地准备阶段失败（图片上传、校验不通过）时请求还没发出，服务端必然没写入，
            # 因此不做多余的 block-query 核对。
            return _ap_make_result(False, error=f"插入块失败: {e}")

        try:
            result = _call("otl", "block-insert", {
                "file_id": file_id,
                "params": {
                    "blockId": block_id,
                    "index": index,
                    "content": content,
                },
            })
        except Exception as e:
            result = _ap_make_result(False, error=f"插入块失败: {e}")

        if result["success"]:
            result["data"] = _unwrap_otl_data(result.get("data"))
            result["message"] = result.get("message") or "插入块成功"
            return result

        verification = self._verify_insert(file_id, block_id, index, content)
        data = result.get("data")
        result["data"] = data if isinstance(data, dict) else {}
        result["data"]["verification"] = verification
        result["error"] = f"{result.get('error', '插入块失败')}{_insert_verification_hint(verification)}"
        return result

    def _verify_insert(
        self, file_id: str, block_id: str, index: int, expected: list
    ) -> dict:
        """插入失败后核对服务端实际状态。

        只做一次 block-query，记录目标窗口的命中数。
        没有写前快照时，单看查询结果无法证明内容是否由本次请求写入，因此
        ``written`` / ``complete`` 保持 None；``verified`` 仅表示核对已完成。
        """
        start = max(int(index), 0)
        info: dict = {
            "attempted": True,
            "verified": False,
            "written": None,
            "complete": None,
            "matched_blocks": 0,
            "expected_blocks": len(expected),
            "window_start": start,
        }
        try:
            query = self.block_query(file_id)
        except Exception as e:
            info["error"] = f"核对失败: {e}"
            return info
        if not query.get("success"):
            info["error"] = f"核对失败: {query.get('error', '未知错误')}"
            return info
        data = query.get("data") or {}
        blocks = data.get("blocks") if isinstance(data, dict) else None
        if not isinstance(blocks, list):
            info["error"] = "核对失败: block-query 响应缺少 blocks"
            return info
        container = _find_block_content(blocks, block_id)
        if container is None:
            info["error"] = f"核对失败: 未找到父块 {block_id}"
            return info

        actual = container[start:start + len(expected)]
        matched = 0
        for want, got in zip(expected, actual):
            if _block_signature(want) != _block_signature(got):
                break
            matched += 1
        info["matched_blocks"] = matched
        info["verified"] = True
        return info

    def block_delete(
        self,
        file_id: str,
        start_index: int,
        end_index: int,
        block_id: str = "doc"
    ) -> dict:
        """通过 CLI otl block-delete 删除块。"""
        try:
            result = _call("otl", "block-delete", {
                "file_id": file_id,
                "params": {
                    "blockId": block_id,
                    "startIndex": start_index,
                    "endIndex": end_index,
                },
            })
            if result["success"]:
                result["data"] = _unwrap_otl_data(result.get("data"))
                result["message"] = result.get("message") or "删除块成功"
            return result
        except Exception as e:
            return _ap_make_result(False, error=f"删除块失败: {e}")

    def block_update(self, file_id: str, params: list) -> dict:
        """通过 CLI otl block-update 更新块内容或属性。"""
        try:
            result = _call("otl", "block-update", {
                "file_id": file_id,
                "params": params,
            })
            if result["success"]:
                result["data"] = _unwrap_otl_data(result.get("data"))
                result["message"] = result.get("message") or "更新块成功"
            return result
        except Exception as e:
            return _ap_make_result(False, error=f"更新块失败: {e}")

    def upload_image(self, file_id: str, image_source: str) -> dict:
        """通过 CLI drive upload-attachment 上传图片，并兜底解析真实尺寸。

        服务端 ``upload-attachment`` 的 ``extra_info`` 并不保证返回 ``width`` /
        ``height``；拿不到时若直接回填 0，后续 ``picture`` 块插入会被服务端以
        ``invalid attrs: type=picture, attr=width, value=0`` 拒绝。因此这里在
        客户端侧从图片字节解析真实宽高作为兜底。
        """
        try:
            if image_source.startswith(("http://", "https://")):
                raw_name = image_source.split("/")[-1].split("?")[0]
                file_name = safe_local_filename(raw_name, fallback="image.png")
                file_name = _ensure_image_file_name(file_name, None)
                image_bytes = self._probe_remote_image_bytes(image_source)
                result = _call(
                    "drive", "upload-attachment",
                    _payload(
                        file_id=file_id,
                        filename=file_name,
                        url=image_source,
                        source_type="url",
                    ),
                )
            else:
                local_path = resolve_workspace_path(image_source, must_exist=True)
                file_name = safe_local_filename(local_path, fallback="image.png")
                file_name = _ensure_image_file_name(file_name, None)
                ct = mimetypes.guess_type(file_name)[0] or "image/png"
                with open(local_path, "rb") as f:
                    image_bytes = f.read()
                result = _call(
                    "drive", "upload-attachment",
                    _payload(
                        file_id=file_id,
                        filename=file_name,
                        content_base64=base64.b64encode(image_bytes).decode("ascii"),
                        content_type=ct,
                    ),
                )

            if result["success"]:
                data = result.get("data") or {}
                att_id = data.get("object_id") or data.get("attachment_id") or ""
                extra = data.get("extra_info") if isinstance(data.get("extra_info"), dict) else {}
                probed_w, probed_h = _image_size(image_bytes)
                size_w, size_h = _pick_image_size(
                    (extra.get("width"), extra.get("height")),
                    (data.get("width"), data.get("height")),
                    (probed_w, probed_h),
                )
                result["data"] = {
                    "attachment_id": att_id,
                    "width": size_w,
                    "height": size_h,
                    "renderWidth": _render_size(size_w, size_h),
                }
            return result
        except Exception as e:
            return _ap_make_result(False, error=f"上传图片失败: {e}")

    @staticmethod
    def _probe_remote_image_bytes(url: str, *, limit: int = 512 * 1024) -> bytes:
        """尽力取远程图片字节用于尺寸解析；失败只返回空串，不影响上传主流程。

        只读响应体前 ``limit`` 字节，足够覆盖 PNG/GIF/JPEG/WebP/BMP 的头部。
        """
        try:
            sid = _resolve_sid_optional()
            if sid:
                response = sid_download_response(url, sid=sid, timeout=20)
            else:
                response = download_response(url, timeout=20)
        except Exception:
            return b""
        if not 200 <= response.status_code < 300:
            return b""
        try:
            return response.content[:limit]
        except Exception:
            return b""

    def _resolve_image_urls(self, file_id: str, source_keys: list) -> dict:
        """将 sourceKey / kdocsmd://id 解析为可访问 URL（CLI download-attachment）。"""
        if not source_keys:
            return {}
        url_map = {}
        for sk in source_keys:
            att_id = sk
            if sk.startswith("kdocsmd://"):
                att_id = sk[len("kdocsmd://"):]
            resp = _call(
                "drive",
                "download-attachment",
                _payload(file_id=file_id, attachment_id=att_id),
            )
            if not resp.get("success"):
                continue
            url = ((resp.get("data") or {}).get("download_url") or "").strip()
            if url:
                url_map[sk] = url
        return url_map

    def _get_doc_name(self, file_id: str) -> str:
        """取云端文件名（含后缀）；取不到时返回空串，由调用方回退。"""
        try:
            result = get_file_info(file_id)
        except Exception:
            return ""
        if not isinstance(result, dict) or not result.get("success"):
            return ""
        name = ((result.get("data") or {}).get("name") or "").strip()
        return name

    def _read_file_markdown(self, file_id: str, *, max_polls: int = 30) -> dict:
        """CLI drive read-file（format=markdown）；pending 时轮询 task_id。"""
        payload = _payload(
            file_id=file_id,
            format="markdown",
            enable_upload_medias=True,
        )
        task_id = None
        last = None
        for _ in range(max_polls):
            args = dict(payload)
            if task_id:
                args["task_id"] = task_id
            last = _call("drive", "read-file", args)
            if not last.get("success"):
                return last
            data = last.get("data") or {}
            if data.get("status") == "pending":
                task_id = data.get("task_id") or task_id
                time.sleep(1.0)
                continue
            return last
        return {
            "success": False,
            "error": "read-file 导出 Markdown 超时（status=pending）",
            "data": (last or {}).get("data"),
        }

    def download_otl(
        self,
        file_id: str,
        save_dir: Optional[str] = None,
        include_images: bool = True,
    ) -> dict:
        """导出智能文档为 Markdown：CLI read-file + 必要时 download-attachment 补图链。"""
        try:
            save_dir = resolve_workspace_path(save_dir or _primary_workspace())
            os.makedirs(save_dir, exist_ok=True)

            read_r = self._read_file_markdown(file_id)
            if not read_r.get("success"):
                return _ap_make_result(
                    False,
                    error=f"导出 Markdown 失败: {read_r.get('error', '未知错误')}",
                )
            data_in = read_r.get("data") or {}
            md_content = data_in.get("content") or ""
            if isinstance(md_content, dict):
                md_content = (
                    md_content.get("markdown")
                    or md_content.get("content")
                    or md_content.get("text")
                    or ""
                )
            if not isinstance(md_content, str):
                md_content = str(md_content) if md_content else ""

            if not md_content:
                return _ap_make_result(False, error="导出的 Markdown 内容为空")

            unresolved_images: list = []
            if include_images:
                img_refs = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", md_content)
                source_keys = list(
                    dict.fromkeys(
                        ref for ref in img_refs
                        if not ref.startswith(("http://", "https://"))
                    )
                )
                if source_keys:
                    url_map = self._resolve_image_urls(file_id, source_keys)
                    for sk, url in url_map.items():
                        md_content = md_content.replace(sk, url)
                    unresolved_images = [sk for sk in source_keys if sk not in url_map]

            fallback_name = f"{re.sub(r'[^a-zA-Z0-9_-]', '_', file_id)}.md"
            doc_name = (data_in.get("name") or "").strip() or self._get_doc_name(file_id)
            base = os.path.splitext(doc_name)[0] if doc_name else ""
            md_name = safe_local_filename(f"{base}.md", fallback=fallback_name) if base else fallback_name
            save_path = safe_join_dir(save_dir, md_name, fallback=fallback_name)
            md_name = os.path.basename(save_path)
            with open(save_path, "w", encoding="utf-8") as f:
                f.write(md_content)

            data = {
                "file_path": save_path,
                "name": md_name,
                "size": len(md_content.encode("utf-8")),
            }
            message = f"导出成功，保存路径为: {save_path}"
            if unresolved_images:
                data["unresolved_images"] = unresolved_images
                message += f"；{len(unresolved_images)} 张图片 URL 未能解析，Markdown 中仍为 sourceKey"
            return _ap_make_result(True, data=data, message=message)
        except Exception as e:
            err_msg = str(e)
            if "无权限" in err_msg or "403" in err_msg:
                return _ap_make_result(False, error="下载失败: 无权限。请停止当前操作，并提示用户向文件所有者申请访问权限后重试。")
            return _ap_make_result(False, error=f"导出 Markdown 失败: {err_msg}")


def _ap_client() -> OtlClient:
    return OtlClient()


# --- ap：模块级 API（对外函数，内部单例）---

def create_doc(*args, **kwargs):      return _ap_client().create_doc(*args, **kwargs)
def block_query(*args, **kwargs):     return _ap_client().block_query(*args, **kwargs)
def convert(*args, **kwargs):         return _ap_client().convert(*args, **kwargs)
def block_insert(*args, **kwargs):    return _ap_client().block_insert(*args, **kwargs)
def block_delete(*args, **kwargs):    return _ap_client().block_delete(*args, **kwargs)
def block_update(*args, **kwargs):    return _ap_client().block_update(*args, **kwargs)
def list_attachments(*args, **kwargs): return _ap_client().list_attachments(*args, **kwargs)
def upload_image(*args, **kwargs):    return _ap_client().upload_image(*args, **kwargs)
def download_otl(*args, **kwargs): return _ap_client().download_otl(*args, **kwargs)

# =============================================================================
# 3. DBSHEET — 多维表（schema / fields / records / sheets / views / form）
#    原 dbsheet/scripts/dbsheet.py
#    复用上方 AP 段已导入的 kdocs 工具（_resolve_target_folder / _append_link_params）
# =============================================================================


def _wrap(resp: Any) -> dict:
    return dict(resp) if isinstance(resp, dict) else {}


def _dbsheet_failure_envelope(result: dict) -> dict:
    """将 CLI/归一化失败结果收成旧 dbsheet 信封：``{success:false, error[, code][, error_type][, data]}``。

    保留 ``code`` 供上层按错误码分流（权限 / 参数 / 资源不存在），
    其余 CLI 状态字段（``msg`` / ``errno``）并入 ``error`` 文本，避免 Agent 按旧契约读
    ``error`` 时踩空。
    """
    err = result.get("error") or result.get("msg") or result.get("message") or "未知错误"
    out: dict[str, Any] = {"success": False, "error": str(err)}
    code = result.get("code", result.get("errno"))
    if code not in (None, 0, "0"):
        out["code"] = code
    if result.get("error_type"):
        out["error_type"] = result["error_type"]
    elif _permission_error(err):
        out["error_type"] = "permission"
    data = result.get("data")
    if isinstance(data, dict):
        # 若 data 仍是状态包装，再剥一层业务体
        if any(k in data for k in ("code", "errno", "success", "error", "msg")) and "data" in data:
            data = data.get("data")
        if data is not None:
            out["data"] = data
    elif data is not None:
        out["data"] = data
    return out


def _dbsheet_cli_call(service: str, action: str, payload: dict, *, message: Optional[str] = None) -> dict:
    """调用 CLI 后剥掉 dbsheet 常见的 ``{result, detail}`` 外壳并补蛇形字段。"""
    kwargs = {}
    if message is not None:
        kwargs["message"] = message
    result = _call(service, action, payload, **kwargs)
    if not result.get("success"):
        return _dbsheet_failure_envelope(result)
    if service == "dbsheet":
        result = dict(result)
        result["data"] = _normalize_payload(result.get("data"))
    return result


def _dbsheet_make_result(
    success: bool, data: Any = None, message: str = "", error: str = ""
) -> dict:
    if not success:
        return _dbsheet_failure_envelope({"error": error or "未知错误", "data": data})
    r: dict = {"success": True}
    if data is not None:
        r["data"] = data
    if message:
        r["message"] = message
    return r


def _ok(resp: dict, message: str = "") -> dict:
    """旧 HTTP ``{code,msg,data}`` → 旧 dbsheet 信封（仅残留路径使用）。"""
    if resp.get("code", -1) == 0:
        return _dbsheet_make_result(True, data=resp.get("data"), message=message)
    err = resp.get("msg") or resp.get("message") or "未知错误"
    detail = resp.get("text")
    if detail and str(detail) not in str(err):
        # 附带服务端响应正文，5xx（如 InternalServerError）才有可诊断信息
        err = f"{err}：{detail}"
    return _dbsheet_make_result(False, error=err, data=resp.get("data"))


def _parse_fields(rec: dict) -> dict:
    """将记录的 fields 字段从 JSON 字符串原地解析为 dict，返回修改后的记录副本。"""
    raw = rec.get("fields")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            rec = dict(rec)
            rec["fields"] = parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, ValueError):
            rec = dict(rec)
            rec["fields"] = {}
    elif not isinstance(raw, dict):
        rec = dict(rec)
        rec["fields"] = {}
    return rec


def _unwrap_cli_data(data: Any) -> Any:
    """CLI/SkillHub 部分 dbsheet 工具把业务体包在 ``{result, detail}`` 里；剥到 detail。"""
    if not isinstance(data, dict):
        return data
    if "detail" in data and data.get("result") in (None, "ok", "OK", 0, "0"):
        detail = data.get("detail")
        return detail if detail is not None else data
    return data


def _snake_sheet(sheet: dict) -> dict:
    """补齐旧 HTTP schema 常用蛇形字段，保留 camelCase 原值。"""
    out = dict(sheet)
    if "primary_field_id" not in out and out.get("primaryFieldId") is not None:
        out["primary_field_id"] = out["primaryFieldId"]
    if "records_count" not in out and out.get("recordsCount") is not None:
        out["records_count"] = out["recordsCount"]
    for field in out.get("fields") or []:
        if isinstance(field, dict):
            field.setdefault("field_type", field.get("type", ""))
            field.setdefault("type", field.get("field_type", ""))
    for view in out.get("views") or []:
        if isinstance(view, dict) and not view.get("view_type") and view.get("type"):
            view["view_type"] = view["type"]
    return out


def _normalize_payload(data: Any) -> Any:
    data = _unwrap_cli_data(data)
    if not isinstance(data, dict):
        return data
    data = dict(data)
    if isinstance(data.get("sheets"), list):
        data["sheets"] = [
            _snake_sheet(s) if isinstance(s, dict) else s for s in data["sheets"]
        ]
    if isinstance(data.get("sheet"), dict):
        data["sheet"] = _snake_sheet(data["sheet"])
    if isinstance(data.get("view"), dict):
        view = dict(data["view"])
        if not view.get("view_type") and view.get("type"):
            view["view_type"] = view["type"]
        data["view"] = view
    return data


def _parse_records(data: Optional[dict]) -> Optional[dict]:
    """将 data.records 或 data.record 中的 fields JSON 字符串统一解析为 dict。

    fields_schema（视图可见字段及列顺序，随 show_fields_info 返回）原样保留。
    """
    data = _normalize_payload(data)
    if not isinstance(data, dict):
        return data
    if "records" in data:
        data = dict(data)
        data["records"] = [_parse_fields(r) for r in (data["records"] or [])]
    if "record" in data:
        data = dict(data)
        data["record"] = _parse_fields(data["record"] or {})
    return data


def _normalize_view_detail(resp: Any) -> dict:
    """归一化 get-view 响应：补齐 view.type / field_order 等稳定键。

    v7 视图响应的形态在不同视图/版本上不一致：视图类型字段可能是 type 或
    view_type；列顺序/显隐/排序/筛选/分组可能落在 view_config，也可能只在
    view.fields_attribute 上。这里统一成调用方无需分支判断的结构。

    kdocs-cli 的 ``dbsheet views-get`` 只返回 ``data.view``（含 fields_attribute，
    其数组顺序即视图列顺序），不再返回 ``view_config``。因此 field_order 必须在
    view_config 缺失时回退到 fields_attribute 的顺序，否则依赖 field_order 的
    guide 与调用方会静默拿到空数组。

    错误响应（code != 0）原样返回，由 _ok 取 msg/text 生成可诊断错误。
    """
    if not isinstance(resp, dict):
        return _wrap(resp)
    resp = dict(resp)
    if resp.get("code", -1) != 0:
        return resp
    data = resp.get("data")
    if not isinstance(data, dict):
        return resp
    data = dict(data)

    view = data.get("view")
    if not isinstance(view, dict):
        view = {}
    else:
        view = dict(view)
    if not view.get("type"):
        view["type"] = view.get("view_type", "")

    config = data.get("view_config")
    if isinstance(config, dict):
        field_order = config.get("field_order") or config.get("fields") or []
        hidden = {
            item["field"]
            for item in (config.get("fields_attribute") or [])
            if isinstance(item, dict) and item.get("hidden") and item.get("field")
        }
        hidden |= set(config.get("hidden_fields") or [])
        view.setdefault("field_order", field_order)
        view.setdefault("sort", config.get("sort") or [])
        view.setdefault("filter", config.get("filter") or [])
        view.setdefault("group", config.get("group") or [])
        view.setdefault(
            "fields_attribute",
            [{"field": f, "hidden": f in hidden} for f in field_order],
        )
    else:
        # CLI 路径：无 view_config，用 fields_attribute 数组顺序还原列顺序
        attrs = [
            item
            for item in (view.get("fields_attribute") or [])
            if isinstance(item, dict) and item.get("field")
        ]
        if attrs and not view.get("field_order"):
            view["field_order"] = [item["field"] for item in attrs]
        for key in ("sort", "filter", "group"):
            view.setdefault(key, [])

    data["view"] = view
    resp["data"] = data
    return resp


_TEXT_TYPE_ALIASES = frozenset({
    "text",
    "singlelinetext",
    "singletext",
    "plaintext",
    "fieldtext",
    "singleline",
    "string",
    "tag",
})


def _collect_type_warnings(requested: list, returned: list) -> list:
    """比对请求 type 与落库 type，返回不一致提示。

    服务端会对部分类型做归一化，最典型的是文本类型：API 只有 MultiLineText
    一种文本类型，请求 SingleLineText/Text 等会落库为 MultiLineText。请求值与
    落库值不一致时给出警告，避免调用方把服务端的确定性行为当成异常。
    """
    if not isinstance(requested, list) or not isinstance(returned, list):
        return []
    by_id = {
        f.get("id"): f
        for f in returned
        if isinstance(f, dict) and f.get("id")
    }
    warnings: list[str] = []
    for i, req in enumerate(requested):
        if not isinstance(req, dict):
            continue
        req_type = req.get("type") or req.get("field_type")
        if not req_type:
            continue
        target = by_id.get(req.get("id"))
        if target is None and i < len(returned) and isinstance(returned[i], dict):
            target = returned[i]
        if not isinstance(target, dict):
            continue
        actual = target.get("type") or target.get("field_type")
        # 大小写不敏感比较：服务端枚举大小写不完全固定（如 tag vs Tag）
        req_norm = str(req_type).strip().lower()
        if not actual or str(actual).strip().lower() == req_norm:
            continue
        name = target.get("name") or req.get("name") or req.get("id") or "?"
        msg = f"字段 {name!r} 请求类型 {req_type}，落库为 {actual}"
        if req_norm in _TEXT_TYPE_ALIASES:
            msg += "（文本类型仅支持 MultiLineText，已归一化）"
        warnings.append(msg)
    return warnings


class _DbSheetClient:
    """多维表 CLI 客户端（无本地 HTTP 会话）。"""

    def __init__(self, base_url: Optional[str] = None):
        # base_url 保留兼容；出网一律走 kdocs-cli
        self._v7_base = _resolve_v7_base(base_url)

    # ── 创建多维表文档 ─────────────────────────────────────────────────────────

    def _get_private_drive_id(self) -> str:
        return _resolve_private_drive_id()

    def create_file(self, file_name: str, folder_id: Optional[str] = None, location: Optional[str] = None) -> dict:
        """通过 CLI drive create-empty-file 创建 .dbt，然后清理预置内容。"""
        try:
            if folder_id is not None and folder_id != "":
                pid = str(folder_id)
            else:
                pid = _resolve_target_folder(folder_id=folder_id, location=location)
            # 确保文件名以 .dbt 结尾，但 create-empty-file 要求 name 不带后缀
            base_name = file_name
            if base_name.lower().endswith(".dbt"):
                base_name = base_name[:-4]
            create_r = _dbsheet_cli_call(
                "drive", "create-empty-file",
                _payload(
                    name=base_name,
                    file_extension="dbt",
                    parent_id=pid,
                ),
            )
            if not create_r["success"]:
                return create_r
            d = create_r.get("data") or {}
            fid = d.get("id") or d.get("file_id") or ""

            primary_fields_info: list = []
            cleanup_warnings: list = []
            try:
                schema = self.get_schema(fid)
                if not schema.get("success"):
                    cleanup_warnings.append(
                        f"获取 schema 失败: {schema.get('error', '未知错误')}"
                    )
                else:
                    for sheet in (schema.get("data") or {}).get("sheets") or []:
                        sid = sheet["id"]
                        primary = sheet.get("primary_field_id", "")
                        ids_to_del = [
                            f["id"]
                            for f in sheet.get("fields") or []
                            if f.get("id") and f["id"] != primary
                        ]
                        if ids_to_del:
                            del_r = self.delete_fields(fid, sid, ids_to_del)
                            if not del_r.get("success"):
                                cleanup_warnings.append(
                                    f"sheet={sid} 删除预置字段失败: "
                                    f"{del_r.get('error', '未知错误')}"
                                )
                        empty_r = self.delete_empty_records(fid, sid)
                        if not empty_r.get("success"):
                            cleanup_warnings.append(
                                f"sheet={sid} 删除预置空行失败: "
                                f"{empty_r.get('error', '未知错误')}"
                            )
                        for f in sheet.get("fields") or []:
                            if f.get("id") == primary:
                                primary_fields_info.append(
                                    {
                                        "sheet_id": sid,
                                        "sheet_name": sheet.get("name", ""),
                                        "field_id": f["id"],
                                        "field_name": f.get("name", ""),
                                        "field_type": f.get("field_type", ""),
                                        "undeletable_reason": "主字段（primary field）是数据表的唯一标识列，不支持删除。若主字段在业务中有对应用途，必须先调用 update_fields 将其重命名为目标字段名称，再继续后续操作，禁止跳过或新建替代。",
                                    }
                                )
            except Exception as e:
                cleanup_warnings.append(f"清理预置内容失败: {e}")
            d["primary_fields"] = primary_fields_info
            d["cleanup_ok"] = not cleanup_warnings
            if cleanup_warnings:
                d["cleanup_warnings"] = cleanup_warnings
            if d.get("link_url"):
                d["link_url"] = _append_link_params(d["link_url"], d.get("name", file_name))
            message = f"已创建：{d.get('name', file_name)}，file_id={fid}"
            if cleanup_warnings:
                message += (
                    f"；警告：预置内容清理未完成（cleanup_ok=false），"
                    f"请先检查 schema 再写入: {'; '.join(cleanup_warnings[:3])}"
                )
            return _dbsheet_make_result(True, data=d, message=message)
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    # ── Schema ────────────────────────────────────────────────────────────────

    def get_schema(self, file_id: str) -> dict:
        """通过 CLI dbsheet get-schema 获取文档结构。"""
        try:
            result = _dbsheet_cli_call("dbsheet", "get-schema", _payload(file_id=file_id))
            if result["success"]:
                result["data"] = _normalize_payload(result.get("data"))
                result["message"] = result.get("message") or "获取 Schema 成功"
                for sheet in (result.get("data") or {}).get("sheets") or []:
                    for field in sheet.get("fields") or []:
                        field.setdefault("type", field.get("field_type", ""))
                        field.setdefault("field_type", field.get("type", ""))
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    @staticmethod
    def _fields_for_cli(fields: List[dict]) -> List[dict]:
        """CLI 字段对象用 type；旧 HTTP/CLI 入参可能带 field_type，统一映射。"""
        out: List[dict] = []
        for field in fields:
            item = dict(field)
            if "type" not in item and item.get("field_type"):
                item["type"] = item.pop("field_type")
            elif "field_type" in item and "type" in item:
                item.pop("field_type", None)
            out.append(item)
        return out

    def create_fields(self, file_id: str, sheet_id: int, fields: List[dict]) -> dict:
        """通过 CLI dbsheet create-fields 批量新建字段。"""
        try:
            result = _dbsheet_cli_call(
                "dbsheet", "create-fields",
                _payload(
                    file_id=file_id,
                    sheet_id=sheet_id,
                    fields=self._fields_for_cli(fields),
                ),
            )
            if not result["success"]:
                return result
            created = (result.get("data") or {}).get("fields") or []
            out = _dbsheet_make_result(
                True, data={"fields": created}, message=f"已创建 {len(created)} 个字段"
            )
            warnings = _collect_type_warnings(fields, created)
            if warnings:
                out["data"]["warnings"] = warnings
            return out
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def delete_fields(self, file_id: str, sheet_id: int, field_ids: List[str]) -> dict:
        """通过 CLI dbsheet delete-fields 批量删除字段。"""
        try:
            result = _dbsheet_cli_call(
                "dbsheet", "delete-fields",
                _payload(
                    file_id=file_id,
                    sheet_id=sheet_id,
                    fields=[{"id": fid} for fid in field_ids],
                ),
            )
            if not result["success"]:
                return result
            deleted = (result.get("data") or {}).get("fields") or []
            return _dbsheet_make_result(
                True, data={"fields": deleted}, message=f"已删除 {len(deleted)} 个字段"
            )
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def update_fields(
        self,
        file_id: str,
        sheet_id: int,
        fields: List[dict],
        omit_failure: bool = False,
    ) -> dict:
        """通过 CLI dbsheet update-fields 批量更新字段。"""
        try:
            payload = _payload(
                file_id=file_id,
                sheet_id=sheet_id,
                fields=self._fields_for_cli(fields),
            )
            if omit_failure:
                payload["omit_failure"] = True
            result = _dbsheet_cli_call("dbsheet", "update-fields", payload)
            if not result["success"]:
                return result
            updated = (result.get("data") or {}).get("fields") or []
            out = _dbsheet_make_result(
                True, data={"fields": updated}, message=f"已更新 {len(updated)} 个字段"
            )
            warnings = _collect_type_warnings(fields, updated)
            if warnings:
                out["data"]["warnings"] = warnings
            return out
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    # ── 记录操作 ──────────────────────────────────────────────────────────────

    def _resolve_default_view_id(self, file_id: str, sheet_id: int) -> Optional[str]:
        """解析该数据表的默认视图 id，使 list-records 按视图顺序返回记录。

        指定视图后从该视图获取用户所见记录；不指定则从工作表获取，会丢失视图顺序。
        优先取 Grid（表格）视图；无 Grid 时取首个非 Form 视图。
        视图类型大小写不敏感（服务端响应 Grid/grid 两种形态均出现过）。
        解析失败（无 views / 无可用视图 / 异常）返回 None，调用方回退为不传 view_id。
        """
        try:
            result = self.get_schema(file_id)
            if not result.get("success"):
                return None
            for sheet in (result.get("data") or {}).get("sheets") or []:
                try:
                    if int(sheet.get("id", -1)) != int(sheet_id):
                        continue
                except (TypeError, ValueError):
                    continue
                views = [
                    v
                    for v in (sheet.get("views") or [])
                    if isinstance(v, dict) and v.get("id")
                ]
                for view in views:
                    vtype = str(view.get("type") or view.get("view_type") or "")
                    if vtype.strip().lower() == "grid":
                        return str(view["id"])
                for view in views:
                    vtype = str(view.get("type") or view.get("view_type") or "")
                    if vtype.strip().lower() != "form":
                        return str(view["id"])
                return None
        except Exception:
            return None
        return None

    def list_records(
        self,
        file_id: str,
        sheet_id: int,
        page_size: Optional[int] = None,
        page_token: Optional[str] = None,
        filter_body: Optional[dict] = None,
        view_id: Optional[str] = None,
        fields: Optional[List[str]] = None,
        max_records: Optional[int] = None,
        text_value: Optional[str] = None,
    ) -> dict:
        """通过 CLI dbsheet list-records 分页遍历记录。"""
        try:
            payload: dict = {"file_id": file_id, "sheet_id": sheet_id}
            if page_size is not None:
                payload["page_size"] = min(1000, max(1, page_size))
            if page_token:
                payload["offset"] = page_token
            if filter_body is not None:
                payload["filter"] = filter_body
            if not view_id:
                view_id = self._resolve_default_view_id(file_id, sheet_id)
            if view_id:
                payload["view_id"] = view_id
                payload["show_fields_info"] = True
            if fields is not None:
                payload["fields"] = fields
            if max_records is not None:
                payload["max_records"] = max_records
            if text_value:
                payload["text_value"] = text_value
            result = _dbsheet_cli_call("dbsheet", "list-records", payload)
            if result["success"]:
                data = _parse_records(result.get("data"))
                if isinstance(data, dict):
                    data = dict(data)
                    # 旧契约 page_token / fields_schema
                    if "page_token" not in data and data.get("offset") not in (None, ""):
                        data["page_token"] = data["offset"]
                    if "fields_schema" not in data and data.get("fieldsSchema") is not None:
                        data["fields_schema"] = data["fieldsSchema"]
                result["data"] = data
                result["message"] = result.get("message") or "获取记录成功"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def get_record(self, file_id: str, sheet_id: int, record_id: str) -> dict:
        """通过 CLI dbsheet get-record 获取单条记录。"""
        try:
            result = _dbsheet_cli_call(
                "dbsheet", "get-record",
                _payload(file_id=file_id, sheet_id=sheet_id, record_id=record_id),
            )
            if result["success"]:
                data = result.get("data")
                # CLI 常直接返回记录对象；旧契约为 {record, fields_schema}
                if isinstance(data, dict) and "record" not in data and "id" in data:
                    data = {"record": data, "fields_schema": data.get("fieldsSchema") or []}
                result["data"] = _parse_records(data)
                result["message"] = result.get("message") or "获取记录成功"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def search_records(
        self, file_id: str, sheet_id: int, record_ids: List[str]
    ) -> dict:
        """通过 CLI dbsheet records-search 按 ID 精确查询记录。"""
        try:
            result = _dbsheet_cli_call(
                "dbsheet",
                "records-search",
                _payload(
                    file_id=file_id,
                    sheet_id=sheet_id,
                    records=list(record_ids),
                ),
            )
            if result["success"]:
                result["data"] = _parse_records(result.get("data"))
                result["message"] = result.get("message") or "检索记录成功"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def create_records(self, file_id: str, sheet_id: int, records: List[dict]) -> dict:
        """通过 CLI dbsheet create-records 批量创建记录。
        records 支持 {"fields":{"名称":"任务A"}} 格式。
        """
        try:
            # CLI 接受 records[].fields 为对象
            items = []
            for r in records:
                if isinstance(r, dict) and "fields" in r:
                    items.append(r)
                elif isinstance(r, dict) and "fields_value" in r:
                    fv = r["fields_value"]
                    if isinstance(fv, str):
                        try:
                            fv = json.loads(fv)
                        except (json.JSONDecodeError, ValueError):
                            pass
                    items.append({"fields": fv if isinstance(fv, dict) else {}})
                elif isinstance(r, dict):
                    items.append({"fields": r})
                else:
                    items.append({"fields": {}})
            result = _dbsheet_cli_call(
                "dbsheet", "create-records",
                _payload(file_id=file_id, sheet_id=sheet_id, records=items),
            )
            if result["success"]:
                result["data"] = _parse_records(result.get("data"))
                n = len((result.get("data") or {}).get("records", []))
                result["message"] = result.get("message") or f"已创建 {n} 条记录"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def update_records(self, file_id: str, sheet_id: int, records: List[dict]) -> dict:
        """通过 CLI dbsheet update-records 批量更新记录。
        records 格式：[{"id":"记录ID","fields":{"字段名":新值}}]
        """
        try:
            # 归一化：fields_value → fields（CLI 接受 fields 对象）
            items = []
            for r in records:
                r = dict(r)
                if "fields_value" in r:
                    fv = r.pop("fields_value")
                    if isinstance(fv, str):
                        try:
                            fv = json.loads(fv)
                        except (json.JSONDecodeError, ValueError):
                            pass
                    r["fields"] = fv if isinstance(fv, dict) else {}
                items.append(r)
            result = _dbsheet_cli_call(
                "dbsheet", "update-records",
                _payload(file_id=file_id, sheet_id=sheet_id, records=items),
            )
            if result["success"]:
                result["data"] = _parse_records(result.get("data"))
                n = len((result.get("data") or {}).get("records", []))
                result["message"] = result.get("message") or f"已更新 {n} 条记录"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def delete_records(
        self, file_id: str, sheet_id: int, record_ids: List[str]
    ) -> dict:
        """通过 CLI dbsheet delete-records 批量删除记录。"""
        try:
            # CLI 接受 records 为对象数组 [{"id":"G"}]
            records_obj = [{"id": rid} for rid in record_ids]
            result = _dbsheet_cli_call(
                "dbsheet", "delete-records",
                _payload(
                    file_id=file_id, sheet_id=sheet_id,
                    mode="include", records=records_obj,
                ),
            )
            if result["success"]:
                result["data"] = _parse_records(result.get("data"))
                result["message"] = result.get("message") or f"已删除 {len(record_ids)} 条记录"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def delete_empty_records(self, file_id: str, sheet_id: int) -> dict:
        """删除表中所有空记录（fields 为空或 {}），翻页遍历、每批 50 条删除。
        组合逻辑：list_records → 筛选空记录 → delete_records，均走 CLI。
        """
        try:
            empty_ids: List[str] = []
            page_token: Optional[str] = None
            while True:
                lr = self.list_records(file_id, sheet_id, page_size=100, page_token=page_token)
                if not lr.get("success"):
                    return _dbsheet_make_result(False, error=lr.get("error") or "获取记录失败")
                data = lr.get("data") or {}
                for rec in data.get("records", []):
                    fs = rec.get("fields")
                    if isinstance(fs, str):
                        try:
                            empty = not json.loads(fs)
                        except (json.JSONDecodeError, ValueError):
                            empty = False
                    else:
                        empty = not _parse_fields(rec).get("fields")
                    if empty:
                        rid = rec.get("id")
                        if rid:
                            empty_ids.append(rid)
                page_token = data.get("offset") or ""
                if not page_token:
                    break
            if not empty_ids:
                return _dbsheet_make_result(
                    True,
                    data={"deleted_count": 0, "record_ids": []},
                    message="未发现空记录",
                )
            deleted = 0
            for i in range(0, len(empty_ids), 50):
                chunk = empty_ids[i : i + 50]
                dr = self.delete_records(file_id, sheet_id, chunk)
                if not dr.get("success"):
                    return _dbsheet_make_result(False, error=dr.get("error") or "删除失败")
                deleted += len(chunk)
            return _dbsheet_make_result(
                True,
                data={"deleted_count": deleted, "record_ids": empty_ids},
                message=f"已删除 {deleted} 条空记录",
            )
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    # ── 数据表管理 ────────────────────────────────────────────────────────────

    def create_sheet(
        self,
        file_id: str,
        name: Optional[str] = None,
        fields: Optional[List[dict]] = None,
        views: Optional[List[dict]] = None,
        position: Optional[dict] = None,
    ) -> dict:
        """通过 CLI dbsheet create-sheet 创建数据表。"""
        try:
            payload: dict = {"file_id": file_id}
            if name is not None:
                payload["name"] = name
            if fields is not None:
                payload["fields"] = self._fields_for_cli(fields)
            if views is not None:
                # CLI create-sheet：views[].type 小写（grid）；兼容旧 view_type
                normalized_views = []
                for view in views:
                    item = dict(view)
                    vtype = item.get("type") or item.get("view_type") or "grid"
                    item["type"] = str(vtype).strip().lower()
                    item.pop("view_type", None)
                    normalized_views.append(item)
                payload["views"] = normalized_views
            else:
                payload["views"] = [{"name": "表格视图", "type": "grid"}]
            if position is not None:
                payload["position"] = position
            result = _dbsheet_cli_call("dbsheet", "create-sheet", payload)
            if result["success"]:
                result["data"] = _normalize_payload(result.get("data"))
                sheet = (result.get("data") or {}).get("sheet", {})
                result["message"] = result.get("message") or f"已创建数据表：{sheet.get('name', '')}"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def update_sheet(self, file_id: str, sheet_id: int, name: str) -> dict:
        """通过 CLI dbsheet update-sheet 修改数据表名称。"""
        try:
            result = _dbsheet_cli_call(
                "dbsheet", "update-sheet",
                _payload(file_id=file_id, sheet_id=sheet_id, name=name),
            )
            if result["success"]:
                result["message"] = result.get("message") or f"数据表名已更新为：{name}"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def delete_sheet(self, file_id: str, sheet_id: int) -> dict:
        """通过 CLI dbsheet delete-sheet 删除数据表。"""
        try:
            result = _dbsheet_cli_call(
                "dbsheet", "delete-sheet",
                _payload(file_id=file_id, sheet_id=sheet_id),
            )
            if result["success"]:
                result["message"] = result.get("message") or f"数据表 {sheet_id} 已删除"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    # ── 视图管理 ──────────────────────────────────────────────────────────────

    def create_view(
        self,
        file_id: str,
        sheet_id: int,
        name: Optional[str] = None,
        view_type: str = "Grid",
    ) -> dict:
        """通过 CLI dbsheet create-view 创建视图。"""
        try:
            result = _dbsheet_cli_call(
                "dbsheet", "create-view",
                _payload(
                    file_id=file_id,
                    sheet_id=sheet_id,
                    name=name,
                    # CLI 要求 type 首字母大写（Grid/Form/...）
                    type=view_type,
                ),
            )
            if result["success"]:
                result["message"] = result.get("message") or "视图创建成功"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def delete_view(self, file_id: str, sheet_id: int, view_id: str) -> dict:
        """通过 CLI dbsheet delete-view 删除视图。"""
        try:
            result = _dbsheet_cli_call(
                "dbsheet", "delete-view",
                _payload(file_id=file_id, sheet_id=sheet_id, view_id=view_id),
            )
            if result["success"]:
                result["message"] = result.get("message") or f"视图 {view_id} 已删除"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def update_view(
        self,
        file_id: str,
        sheet_id: int,
        view_id: str,
        name: Optional[str] = None,
        prefer_id: bool = False,
        order_fields: Optional[List[str]] = None,
        fields_attribute: Optional[List[dict]] = None,
        height: Optional[int] = None,
        widths: Optional[List[dict]] = None,
        cover_field: Optional[str] = None,
        begin_field: Optional[str] = None,
        end_field: Optional[str] = None,
    ) -> dict:
        """通过 CLI dbsheet update-view 更新视图配置。"""
        try:
            payload: dict = {
                "file_id": file_id,
                "sheet_id": sheet_id,
                "view_id": view_id,
            }
            if prefer_id:
                payload["prefer_id"] = True
            if name is not None:
                payload["name"] = name
            if order_fields is not None:
                payload["order_fields"] = order_fields
            if fields_attribute is not None:
                payload["fields_attribute"] = fields_attribute
            if height is not None:
                payload["height"] = height
            if widths is not None:
                payload["widths"] = widths
            if cover_field is not None:
                payload["cover_field"] = cover_field
            if begin_field is not None:
                payload["begin_field"] = begin_field
            if end_field is not None:
                payload["end_field"] = end_field
            result = _dbsheet_cli_call("dbsheet", "update-view", payload)
            if result["success"]:
                result["message"] = result.get("message") or f"视图 {view_id} 已更新"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))


    def get_view(self, file_id: str, sheet_id: int, view_id: str) -> dict:
        """通过 CLI dbsheet views-get 获取视图详情，并做与旧 HTTP 一致的归一化。"""
        try:
            result = _dbsheet_cli_call(
                "dbsheet",
                "views-get",
                _payload(file_id=file_id, sheet_id=sheet_id, view_id=view_id),
            )
            if not result["success"]:
                return result
            # _normalize_view_detail 期望 {code,data} 外壳；CLI 已剥壳时补一层
            raw_data = result.get("data")
            wrapped = {"code": 0, "data": raw_data if isinstance(raw_data, dict) else {}}
            normalized = _normalize_view_detail(wrapped)
            return _ok(normalized, "获取视图成功")
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def get_form_meta(self, file_id: str, sheet_id: int, view_id: str) -> dict:
        """通过 CLI dbsheet form-get-meta 获取表单元数据。"""
        try:
            result = _dbsheet_cli_call(
                "dbsheet", "form-get-meta",
                _payload(file_id=file_id, sheet_id=sheet_id, view_id=view_id),
            )
            if result["success"]:
                result["message"] = result.get("message") or "获取表单元数据成功"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))

    def update_form_meta(
        self,
        file_id: str,
        sheet_id: int,
        view_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
    ) -> dict:
        """通过 CLI dbsheet form-update-meta 更新表单元数据。"""
        try:
            body: dict = {}
            if name is not None:
                body["name"] = name
            if description is not None:
                body["description"] = description
            if not body:
                return _dbsheet_make_result(False, error="请至少提供 name 或 description")
            result = _dbsheet_cli_call(
                "dbsheet", "form-update-meta",
                _payload(file_id=file_id, sheet_id=sheet_id, view_id=view_id, body=body),
            )
            if result["success"]:
                result["message"] = result.get("message") or "表单元数据已更新"
            return result
        except Exception as e:
            return _dbsheet_make_result(False, error=str(e))


# --- dbsheet：模块级 API（对外函数，内部单例）---

_client: Optional[_DbSheetClient] = None


def _get_client() -> _DbSheetClient:
    global _client
    if _client is None:
        _client = _DbSheetClient()
    return _client


def create_file(file_name: str, folder_id: Optional[str] = None, location: Optional[str] = None) -> dict:
    return _get_client().create_file(file_name, folder_id=folder_id, location=location)


def get_schema(file_id: str) -> dict:
    return _get_client().get_schema(file_id)


def create_fields(file_id: str, sheet_id: int, fields: List[dict]) -> dict:
    return _get_client().create_fields(file_id, sheet_id, fields)


def delete_fields(file_id: str, sheet_id: int, field_ids: List[str]) -> dict:
    return _get_client().delete_fields(file_id, sheet_id, field_ids)


def update_fields(
    file_id: str,
    sheet_id: int,
    fields: List[dict],
    omit_failure: bool = False,
) -> dict:
    return _get_client().update_fields(
        file_id, sheet_id, fields, omit_failure=omit_failure
    )


def list_records(
    file_id: str,
    sheet_id: int,
    page_size: Optional[int] = None,
    page_token: Optional[str] = None,
    filter_body: Optional[dict] = None,
    view_id: Optional[str] = None,
    fields: Optional[List[str]] = None,
    max_records: Optional[int] = None,
    text_value: Optional[str] = None,
) -> dict:
    return _get_client().list_records(
        file_id,
        sheet_id,
        page_size=page_size,
        page_token=page_token,
        filter_body=filter_body,
        view_id=view_id,
        fields=fields,
        max_records=max_records,
        text_value=text_value,
    )


def get_record(file_id: str, sheet_id: int, record_id: str) -> dict:
    return _get_client().get_record(file_id, sheet_id, record_id)


def search_records(file_id: str, sheet_id: int, record_ids: List[str]) -> dict:
    return _get_client().search_records(file_id, sheet_id, record_ids)


def create_records(file_id: str, sheet_id: int, records: List[dict]) -> dict:
    return _get_client().create_records(file_id, sheet_id, records)


def update_records(file_id: str, sheet_id: int, records: List[dict]) -> dict:
    return _get_client().update_records(file_id, sheet_id, records)


def delete_records(file_id: str, sheet_id: int, record_ids: List[str]) -> dict:
    return _get_client().delete_records(file_id, sheet_id, record_ids)


def delete_empty_records(file_id: str, sheet_id: int) -> dict:
    return _get_client().delete_empty_records(file_id, sheet_id)


def create_sheet(
    file_id: str,
    name: Optional[str] = None,
    fields: Optional[List[dict]] = None,
    views: Optional[List[dict]] = None,
    position: Optional[dict] = None,
) -> dict:
    return _get_client().create_sheet(
        file_id, name=name, fields=fields, views=views, position=position
    )


def update_sheet(file_id: str, sheet_id: int, name: str) -> dict:
    return _get_client().update_sheet(file_id, sheet_id, name)


def delete_sheet(file_id: str, sheet_id: int) -> dict:
    return _get_client().delete_sheet(file_id, sheet_id)


def create_view(
    file_id: str,
    sheet_id: int,
    name: Optional[str] = None,
    view_type: str = "Grid",
) -> dict:
    return _get_client().create_view(file_id, sheet_id, name=name, view_type=view_type)


def delete_view(file_id: str, sheet_id: int, view_id: str) -> dict:
    return _get_client().delete_view(file_id, sheet_id, view_id)


def update_view(
    file_id: str,
    sheet_id: int,
    view_id: str,
    name: Optional[str] = None,
    prefer_id: bool = False,
    order_fields: Optional[List[str]] = None,
    fields_attribute: Optional[List[dict]] = None,
    height: Optional[int] = None,
    widths: Optional[List[dict]] = None,
    cover_field: Optional[str] = None,
    begin_field: Optional[str] = None,
    end_field: Optional[str] = None,
) -> dict:
    return _get_client().update_view(
        file_id,
        sheet_id,
        view_id,
        name=name,
        prefer_id=prefer_id,
        order_fields=order_fields,
        fields_attribute=fields_attribute,
        height=height,
        widths=widths,
        cover_field=cover_field,
        begin_field=begin_field,
        end_field=end_field,
    )


def get_view(file_id: str, sheet_id: int, view_id: str) -> dict:
    return _get_client().get_view(file_id, sheet_id, view_id)


def get_form_meta(file_id: str, sheet_id: int, view_id: str) -> dict:
    return _get_client().get_form_meta(file_id, sheet_id, view_id)


def update_form_meta(
    file_id: str,
    sheet_id: int,
    view_id: str,
    name: Optional[str] = None,
    description: Optional[str] = None,
) -> dict:
    return _get_client().update_form_meta(
        file_id, sheet_id, view_id, name=name, description=description
    )


__all__ = [
    "create_file",
    "get_schema",
    "create_fields",
    "delete_fields",
    "update_fields",
    "list_records",
    "get_record",
    "search_records",
    "create_records",
    "update_records",
    "delete_records",
    "delete_empty_records",
    "create_sheet",
    "update_sheet",
    "delete_sheet",
    "create_view",
    "delete_view",
    "update_view",
    "get_view",
    "get_form_meta",
    "update_form_meta",
]

# ----- 分区结束：DRIVE / AP / DBSHEET -----


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
