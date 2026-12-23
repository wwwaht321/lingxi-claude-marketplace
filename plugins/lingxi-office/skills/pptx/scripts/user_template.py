"""个人 PPTX 模板：列出当前用户已上传的模板，并把选中模板的资源预取到工作区。

预取目录结构与 Agent 做同款注入的 <pptx_template> 一致（raw/、shots/slide_NNN.png），
供 template_ppt.md 直接使用。下载逻辑对齐 lingxi-agents common.FetchPptxTemplate：
原件下载到内存后直接解压，工作区中不落 pptx 文件。
"""

from __future__ import annotations

import io
import shutil
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import requests

from transcoder_api import _build_cookies, _build_headers, _build_url, _parse_api_response

_API_PATH = "/api/aioffice/v1/ppt/pptx_templates/user"
_PAGE_LIMIT = 100  # 服务端单页上限
_API_TIMEOUT = 30
_SOURCE_TIMEOUT = 120  # 与 Agent 侧原件下载超时一致
_SHOT_TIMEOUT = 30
_MAX_PARALLEL_SHOTS = 3  # 与 Agent 侧截图下载并发一致


def _call_api(method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    resp = requests.request(
        method, _build_url(path), headers=_build_headers(), cookies=_build_cookies(), timeout=_API_TIMEOUT, **kwargs
    )
    resp.raise_for_status()
    data = _parse_api_response(resp)
    if "error" in data:
        raise RuntimeError(data["error"])
    return data


def list_user_templates() -> list[dict[str, str]]:
    """返回当前用户解析完成的模板 [{theme_id, theme_name}]，按上传时间倒序。"""
    templates: list[dict[str, str]] = []
    offset = 0
    while True:
        data = _call_api("POST", _API_PATH, json={"offset": offset, "limit": _PAGE_LIMIT})
        page = data.get("templates") or []
        templates += [
            {"theme_id": t["theme_id"], "theme_name": t["theme_name"]} for t in page if t.get("status") == "ready"
        ]
        if not data.get("has_more"):
            return templates
        offset += len(page)


def _download(url: str, timeout: int, label: str) -> bytes:
    try:
        resp = requests.get(url, timeout=timeout)
        resp.raise_for_status()
    except requests.RequestException as e:
        # 异常信息里带签名链接，只保留异常类型和状态码
        status = getattr(e.response, "status_code", None)
        raise RuntimeError(f"下载{label}失败：{type(e).__name__}" + (f" HTTP {status}" if status else "")) from None
    return resp.content


def fetch_template(theme_id: str, out_dir: Path) -> None:
    """在系统临时目录组装模板资源，全部成功后复制到 out_dir。

    沙箱禁止脚本永久删除工作区文件（系统临时目录可以删），因此不在工作区内组装和清理。
    完成情况由调用方通过进程退出码判断（后台执行时用 await 等待）。
    """
    staging = Path(tempfile.mkdtemp(prefix="pptx_template_"))
    try:
        assets = _call_api("GET", f"{_API_PATH}/{theme_id}/assets")
        shots = staging / "shots"
        shots.mkdir()

        def extract_source() -> None:
            source = _download(assets["source_url"], _SOURCE_TIMEOUT, "模板原件")
            zipfile.ZipFile(io.BytesIO(source)).extractall(staging / "raw")

        def save_shot(page: int, url: str) -> None:
            (shots / f"slide_{page:03d}.png").write_bytes(_download(url, _SHOT_TIMEOUT, f"第 {page} 页截图"))

        # 原件与截图并行，截图并发上限 _MAX_PARALLEL_SHOTS
        with ThreadPoolExecutor(1 + _MAX_PARALLEL_SHOTS) as pool:
            futures = [pool.submit(extract_source)]
            futures += [pool.submit(save_shot, i, url) for i, url in enumerate(assets["screenshot_urls"], 1)]
            for f in futures:
                f.result()

        shutil.copytree(staging, out_dir, dirs_exist_ok=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
