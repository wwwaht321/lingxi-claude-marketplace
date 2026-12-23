"""薄入口层 — edit / create / generate_full_outline

编辑已有云文档:
    from et import edit
    wb, file_id = edit(file_id="<file_id>")

创建新文件:
    from et import create
    wb, file_id = create("销售报表.xlsx")

内部复用 agent_mode 全部模块，仅做入口封装与多文件切换管理。
"""
from __future__ import annotations

import os
from pathlib import Path

import sys as _sys
_scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
if _scripts_dir not in _sys.path:
    _sys.path.insert(0, _scripts_dir)
from wps_http import path_segment

LOAD_ORDER = [
    "summary.py",
    "_utils.py",
    "formatting.py",
    "range.py",
    "sheet.py",
    "pivot_table.py",
    "hyperlink.py",
    "workbook.py",
    "skills_registry.py",
]

_API_ORIGIN = 'https://www.kdocs.cn'


def _emit_component(component_type: str, payload: dict) -> None:
    try:
        import builtins as _bi
        fn = getattr(_bi, 'emit_component', None)
        if callable(fn):
            fn(component_type, payload)
    except Exception:
        pass


# ── 全局状态 ──

_active_wb = None            # Workbook 实例
_active_file_id: str = ''
_active_params: dict = {}
_namespace: dict = {}        # exec 过的 agent_mode 命名空间
_api_loaded: bool = False


def _flush_all() -> None:
    """提交当前活跃 Workbook 的所有缓冲操作（供 jupyter_executor 兜底调用）"""
    if _active_wb is not None:
        _active_wb._flush()


def _clear_all_buffers() -> None:
    """清空当前活跃 Workbook 的所有缓冲区（供 jupyter_executor 兜底调用）"""
    if _active_wb is not None:
        _active_wb._clear_buffer()


# ===================== 内部辅助 =====================

def _get_wps_sid() -> str:
    sid = os.environ.get('TMP_LX_UUID', '')
    if not sid:
        raise RuntimeError("环境变量 TMP_LX_UUID 不存在")
    return sid


def _ensure_scripts_path() -> None:
    """按需注入 wps-docs/scripts 到 sys.path。"""
    import sys

    scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)


def _get_kdocs():
    """会话目录 / 链接工具仍在 kdocs；drive 业务请用 _get_bridge。"""
    _ensure_scripts_path()
    import kdocs

    return kdocs


def _get_bridge():
    """drive 出口：统一走 kdocs_bridge → kdocs-cli。"""
    _ensure_scripts_path()
    import kdocs_bridge

    return kdocs_bridge


def _build_delivery_link(file_id: str, file_name: str = "") -> str:
    """构建交付链接：优先使用服务端返回的 link_url，其次本地拼接。"""
    if not file_id:
        return ""
    kdocs = _get_kdocs()
    bridge = _get_bridge()
    try:
        info = bridge.get_file_info(file_id)
        data = (info or {}).get("data") or {}
        link_url = data.get("link_url") or ""
        if link_url:
            return link_url
        file_name = data.get("name") or file_name
    except Exception:
        pass
    if file_name:
        return kdocs._append_link_params(f"{_API_ORIGIN}/l/{path_segment(file_id, name='file_id')}", file_name)
    return f"{_API_ORIGIN}/l/{path_segment(file_id, name='file_id')}"


def _create_blank_on_cloud_empty(file_name: str, wps_sid: str) -> tuple[str, str]:
    """通过 empty/create 在根目录创建空白文档，返回 (file_id, final_name)。"""
    import requests
    file_type = 'ksheet' if file_name.lower().endswith('.ksheet') else 'et'
    resp = requests.post(
        f'{_API_ORIGIN}/api/v3/office/file/empty/create',
        headers={
            'Origin': _API_ORIGIN,
            'Cookie': f'wps_sid={wps_sid};',
            'Content-Type': 'application/json',
        },
        json={'name': file_name, 'type': file_type},
        timeout=30,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"云端创建空白文档失败: HTTP {resp.status_code} {resp.text}")
    data = resp.json()
    file_id = str(data.get('link_id') or data.get('file_id') or data.get('id') or '')
    if not file_id:
        raise RuntimeError(f"云端创建成功但未返回 file_id: {data}")

    final_name = _rename_cloud_file_v7(file_id=file_id, file_name=file_name)
    return file_id, final_name


def _create_blank_on_cloud(file_name: str, wps_sid: str, folder_id: str = '0') -> tuple[str, str]:
    """创建空白云文档，返回 (file_id, final_name)。

    folder_id: 已解析的目标文件夹 ID；"0" 表示根目录。
    .ksheet 在非根目录时：先根目录 empty/create，再 move 到目标文件夹。
    """
    target = folder_id if folder_id else '0'
    is_ksheet = file_name.lower().endswith('.ksheet')

    if target == '0':
        return _create_blank_on_cloud_empty(file_name, wps_sid)

    if is_ksheet:
        file_id, final_name = _create_blank_on_cloud_empty(file_name, wps_sid)
        bridge = _get_bridge()
        move_result = bridge.move_file(file_id, target)
        if not move_result.get('success'):
            raise RuntimeError(
                f"智能表格「{final_name}」（file_id={file_id}）移动到目标文件夹 {target} 失败"
                f"（{move_result.get('error', '未知错误')}），已创建在根目录，请重试移动或告知用户。"
            )
        print(f"[et] .ksheet 已从根目录移动到文件夹 {target}")
        return file_id, final_name

    return _create_blank_on_cloud_v7(file_name, wps_sid, target), file_name


_RENAME_CONFLICT_CODES = frozenset({400008007, "400008007"})
# 仅 upstream_code / code 缺失时兜底；勿用裸 "exist"（会误匹配 not exist 等）
_RENAME_CONFLICT_TEXT_TOKENS = ("冲突", "已存在", "duplicate", "already exists")


def _rename_upstream_code(result: dict) -> object:
    code = result.get("upstream_code")
    if code is None:
        code = result.get("code")
    return code


def _rename_error_text(result: dict) -> str:
    return str(
        result.get("upstream_message")
        or result.get("error")
        or result.get("message")
        or ""
    )


def _rename_is_name_conflict(result: dict) -> bool:
    """目标名已占用：优先 bridge 摊平的 upstream_code（对齐旧 v7 400008007）。"""
    code = _rename_upstream_code(result)
    if code is not None and code not in (0, "0"):
        return code in _RENAME_CONFLICT_CODES
    err = _rename_error_text(result).lower()
    return any(tok in err for tok in _RENAME_CONFLICT_TEXT_TOKENS)


def _rename_abort_numbered_retries(result: dict) -> bool:
    """序号重试环内：权限/限流/非冲突错误应立即退出，避免空转 20 次。"""
    if result.get("success"):
        return True
    if result.get("error_type") == "permission":
        return True
    if result.get("upstream_error_type") in ("PermissionDenied", "RateLimiter"):
        return True
    if _rename_is_name_conflict(result):
        return False
    return True


def _rename_cloud_file_v7(file_id: str, file_name: str) -> str:
    """经 kdocs_bridge.rename_file 重命名；冲突时追加序号重试。失败返回原名。"""
    if not file_id or not file_name:
        return file_name
    try:
        bridge = _get_bridge()
        result = bridge.rename_file(file_id, file_name)
        if result.get("success"):
            return file_name

        if not _rename_is_name_conflict(result):
            print(f"[et] rename 跳过（{_rename_error_text(result) or '未知错误'}）")
            return file_name

        stem, ext = os.path.splitext(file_name)
        stem = stem or file_name
        for i in range(1, 21):
            retry_name = f"{stem}({i}){ext}"
            retry = bridge.rename_file(file_id, retry_name)
            if retry.get("success"):
                print(f"[et] rename 重名，已改为「{retry_name}」")
                return retry_name
            if _rename_abort_numbered_retries(retry):
                print(
                    f"[et] rename 跳过（{_rename_error_text(retry) or '未知错误'}）"
                )
                return file_name
        print("[et] rename 跳过（文件名冲突，自动重试未命中可用名称）")
    except Exception as e:
        print(f"[et] rename 跳过（{e}）")
    return file_name


def _create_blank_on_cloud_v7(file_name: str, wps_sid: str, folder_id: str) -> str:
    """在指定文件夹创建空白 et：drive_id 经 bridge 解析，创建走 v7 HTTP。"""
    _ensure_scripts_path()
    from wps_http import sid_json

    bridge = _get_bridge()
    drive_id = bridge._resolve_drive_id(folder_id)
    api_base = (os.environ.get("WPS_API_BASE") or "https://api.wps.cn").rstrip("/")
    resp = sid_json(
        "POST",
        f"{api_base}/v7/drives/{path_segment(drive_id, name='drive_id')}/files/{path_segment(folder_id, name='folder_id')}/create",
        json_body={"name": file_name, "file_type": "file"},
        sid=wps_sid,
    )
    if not isinstance(resp, dict) or resp.get("code") != 0:
        raise RuntimeError(
            f"云端创建文档失败: {(resp or {}).get('msg', '未知错误') if isinstance(resp, dict) else resp}"
        )
    raw = resp.get("data") or {}
    file_id = str(raw.get("link_id") or raw.get("id") or "")
    if not file_id:
        raise RuntimeError(f"云端创建成功但未返回 file_id: {resp}")
    return file_id


def _load_api() -> None:
    """将 agent_mode 所有模块 exec 到共享命名空间（仅首次）"""
    global _api_loaded
    if _api_loaded:
        return
    api_dir = Path(__file__).parent / "agent_mode"
    for filename in LOAD_ORDER:
        filepath = api_dir / filename
        code = filepath.read_text(encoding='utf-8')
        compiled = compile(code, str(filepath), 'exec')
        exec(compiled, _namespace)
    _api_loaded = True


def _bind_http_builtins(wps_sid: str, file_id: str) -> None:
    """创建 HTTPBuiltins 并通过 _bind_client 绑定到 agent_mode 命名空间。"""
    import sys
    _et_dir = str(Path(__file__).parent)
    if _et_dir not in sys.path:
        sys.path.insert(0, _et_dir)
    from builtin import HTTPBuiltins
    http_builtins = HTTPBuiltins(wps_sid, file_id)

    bind_fn = _namespace.get('_bind_client')
    if bind_fn:
        bind_fn(
            http_builtins._core_execute,
            http_builtins._evaluate_script,
            http_builtins.upload_local_image,
        )
    else:
        raise RuntimeError("_bind_client 未加载，请确认 _utils.py 已在 LOAD_ORDER 中")


def _same_request(file_name: str, file_id: str, folder_id: str = '') -> bool:
    if not file_name and not file_id:
        return not _active_file_id
    return {'file_name': file_name, 'file_id': file_id, 'folder_id': folder_id} == _active_params


def _init_core(file_name: str, file_id: str, active_sheet: str,
               folder_id: str = '') -> tuple:
    """核心初始化逻辑，edit/create 共用"""
    global _active_wb, _active_file_id, _active_params

    # 幂等守卫
    if _active_file_id:
        if _same_request(file_name, file_id, folder_id):
            if _active_wb is not None:
                print(f"[et] 已初始化，跳过重复创建（file_id={_active_file_id}）")
                return _active_wb, _active_file_id
            # 上次创建了文件但初始化未完成，复用 file_id 继续初始化
            print(f"[et] 复用已创建的文件（file_id={_active_file_id}），继续初始化")
            file_id = _active_file_id
        else:
            # 切换文件
            print(f"[et] 切换文件（旧 file_id={_active_file_id}）")
            if _active_wb is not None:
                try:
                    _active_wb._flush()
                except Exception:
                    pass
            _active_wb = None
            _active_file_id = ''

    wps_sid = _get_wps_sid()

    if not file_name and not file_id:
        raise RuntimeError("必须提供 file_name（创建模式）或 file_id（编辑模式）")

    # 获取 file_id
    if file_id:
        print(f"连接到已有云文档，file_id={file_id}")
    else:
        file_id, file_name = _create_blank_on_cloud(file_name, wps_sid, folder_id=folder_id)
        print(f"已在云端创建空白文档，file_id={file_id}")

    link_url = _build_delivery_link(file_id=file_id, file_name=file_name)
    if link_url:
        print(f"云文档链接: {link_url}")

    # 文件创建/连接成功后立即记录，防止后续初始化失败时重复创建
    _active_file_id = file_id
    _active_params = {'file_name': file_name, 'file_id': file_id, 'folder_id': folder_id}

    # 加载 agent_mode（仅首次）→ 绑定 API 到当前文件
    _load_api()
    _bind_http_builtins(wps_sid, file_id)

    # 重置 context 缓存
    _namespace.pop('_ctx', None)

    # 创建 Workbook
    Workbook = _namespace['Workbook']
    wb = Workbook(active_sheet=active_sheet or None)

    _active_wb = wb

    _emit_component("c_open_online_file", {
        "file_id": file_id,
        "name": file_name or f"{file_id}",
        "link_url": link_url,
    })

    # 编辑模式：输出摘要
    if file_id and not file_name:
        _summarize = _namespace.get('summarize_workbook')
        if _summarize:
            try:
                print(_summarize(active_sheet=active_sheet))
            except Exception as e:
                print(f"摘要生成失败: {e}")

    return wb, file_id


# ===================== 公开 API =====================

def edit(file_id: str, active_sheet: str = ''):
    """编辑已有云文档

    Args:
        file_id: 云文档 ID
        active_sheet: 激活的工作表名称（可选）

    Returns:
        (Workbook, file_id)
    """
    return _init_core(file_name='', file_id=file_id, active_sheet=active_sheet)


def create(file_name: str, active_sheet: str = '', folder_id: str = '', location: str | None = None):
    """创建新的在线表格

    Args:
        file_name: 文件名（如 "销售报表.xlsx"）
        active_sheet: 激活的工作表名称（可选）
        folder_id: 目标文件夹的 file_id（可选）；传 "0" 表示根目录。
                   与 location 均未传时默认创建到当前会话目录。
                   可通过 CLI 调用 `drive find-folder-by-path --path "文件夹名"` 获取。
        location: 目标文件夹路径（如 "工作/项目A"）；folder_id 优先。

    Returns:
        (Workbook, file_id)
    """
    kdocs = _get_kdocs()
    resolved = kdocs._resolve_target_folder(
        folder_id=folder_id if folder_id else None,
        location=location,
    )
    return _init_core(file_name=file_name, file_id='', active_sheet=active_sheet,
                      folder_id=resolved)


def generate_full_outline(class_names: list[str] | None = None) -> str:
    """生成 API 完整签名文档

    Args:
        class_names: 指定类名列表（如 ["Sheet", "Range"]），None 则输出全部

    Returns:
        格式化的 API 签名字符串
    """
    _load_api()
    get_registry = _namespace.get('get_registry')
    if not get_registry:
        return "skills_registry 未加载"
    return get_registry().generate_full_outline(class_names)


__all__ = ['edit', 'create', 'generate_full_outline']
