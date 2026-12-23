"""本地 WO 文档路由判定（内部实现，不对外暴露）。"""

from __future__ import annotations

import os
import urllib.parse
from typing import Any, Mapping

LOCAL_DOC_ID_SUFFIX = "_local"
SKILL_SERVER_ENV = "KDOCS_LOCAL_SKILL_SERVER"
APP_ID_ENV = "KDOCS_CLI_APP_ID"


class LocalSkillServerUnavailableError(RuntimeError):
    """本地 WO 文档路由时缺少有效的 KDOCS_LOCAL_SKILL_SERVER。"""


def is_local_doc_id(doc_id: object) -> bool:
    """file_id / link_id 以 '_local' 结尾时判定为本地 WO 文档。"""
    if not isinstance(doc_id, str):
        return False
    stripped = doc_id.strip()
    return stripped.endswith(LOCAL_DOC_ID_SUFFIX) and len(stripped) > len(LOCAL_DOC_ID_SUFFIX)


def is_local_params(params: Mapping[str, Any]) -> bool:
    """检查请求参数中的 file_id / link_id 是否属于本地 WO 文档。"""
    return is_local_doc_id(params.get("file_id")) or is_local_doc_id(params.get("link_id"))


def skill_server_url() -> str:
    """动态读取宿主按轮次注入的 skill_server 地址；去除尾斜杠，空串表示未注入。"""
    return (os.environ.get(SKILL_SERVER_ENV) or "").strip().rstrip("/")


def current_app_id() -> str:
    """动态读取宿主按轮次注入的 KDOCS_CLI_APP_ID；空串表示未注入。"""
    return (os.environ.get(APP_ID_ENV) or "").strip()


def split_local_endpoint(url: str) -> tuple[str, str, str]:
    """将本地 WO 服务地址拆分为 (dial_url, host_header, origin_header)。

    仅针对本机 http:// 的 *.localhost 端点（如 http://kdocs.localhost:19090）执行改写：
    Windows 系统 DNS 不解析 *.localhost，而 local-editor 又强制校验 Host 头匹配原域名。
    遇到 http://*.localhost 时将拨号地址改写为 127.0.0.1（保留 port / path），同时返回
    原始 netloc 作为 Host 头传给 kdocs-cli 的 --host 参数或 HTTP 请求头，避免 DNS 失败与
    403 loopback_required。

    注意：https:// 不改写为 127.0.0.1，避免 TLS SNI 与证书主机名按 127.0.0.1 校验失败。
    """
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        return "", "", ""
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    hostname = (parsed.hostname or "").lower()
    if scheme == "http" and parsed.netloc and hostname.endswith(".localhost"):
        host_header = parsed.netloc.rsplit("@", 1)[-1]
        origin_header = f"{scheme}://{host_header}"
        try:
            port = parsed.port
        except ValueError:
            port = None
        dial_netloc = f"127.0.0.1:{port}" if port is not None else "127.0.0.1"
        dial_url = urllib.parse.urlunsplit(
            (scheme, dial_netloc, parsed.path, parsed.query, parsed.fragment)
        ).rstrip("/")
        return dial_url, host_header, origin_header
    origin_header = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else cleaned
    return cleaned, "", origin_header


def resolve_cli_route(params: Mapping[str, Any]) -> tuple[str, str, str]:
    """按文档 ID 格式互斥选择路由参数，返回 (endpoint, host_header, app_id)。

    - ID 带 '_local' 后缀（本地 WO 文档）：仅使用 KDOCS_LOCAL_SKILL_SERVER（必要时拆分为
      127.0.0.1 拨号地址 + --host 头），绝不附带 appid；若未配置 KDOCS_LOCAL_SKILL_SERVER
      则直接抛出 LocalSkillServerUnavailableError，禁止静默回退到云端默认端点。
    - 其他 ID：仅使用 KDOCS_CLI_APP_ID，绝不附带 endpoint / host。
    """
    if is_local_params(params):
        dial_url, host_header, _ = split_local_endpoint(skill_server_url())
        if not dial_url:
            raise LocalSkillServerUnavailableError(
                f"本地编辑服务未就绪（缺少 {SKILL_SERVER_ENV}），无法访问该文档，请勿重试"
            )
        return dial_url, host_header, ""
    return "", "", current_app_id()


def normalize_cli_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """构造传给 kdocs-cli 的参数：本地 WO 文档保留完整 '_local' 后缀，仅将 link_id 转为 file_id。"""
    normalized = dict(params)
    if not is_local_params(normalized):
        return normalized
    if is_local_doc_id(normalized.get("file_id")):
        normalized["file_id"] = normalized["file_id"].strip()
    if is_local_doc_id(normalized.get("link_id")):
        local_id = normalized.pop("link_id").strip()
        normalized.setdefault("file_id", local_id)
    return normalized


__all__ = [
    "LOCAL_DOC_ID_SUFFIX",
    "SKILL_SERVER_ENV",
    "APP_ID_ENV",
    "LocalSkillServerUnavailableError",
    "is_local_doc_id",
    "is_local_params",
    "skill_server_url",
    "current_app_id",
    "split_local_endpoint",
    "resolve_cli_route",
    "normalize_cli_params",
]
