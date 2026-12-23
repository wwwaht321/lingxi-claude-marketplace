"""内置 PPTX 模板：模板清单随技能发布（templates_index.json），模板文件（封面 HTML、风格参考图、assets）
每套打包为一个 zip 放在 KS3，匹配到模板后再下载解压到工作区。
"""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

from user_template import _call_api, _download

_INDEX_PATH = Path(__file__).resolve().parent.parent / "reference" / "templates" / "templates_index.json"
_API_PATH = "/api/aioffice/v1/ppt/pptx_templates/builtin"
_ARCHIVE_TIMEOUT = 120


def fetch_builtin_template(template_id: str, out_dir: Path) -> dict[str, str]:
    """下载内置模板到 out_dir，返回模板目录及封面 HTML、风格参考图的路径。

    在系统临时目录解压，成功后再复制到 out_dir（沙箱禁止脚本永久删除工作区文件）。
    """
    with open(_INDEX_PATH, encoding="utf-8") as f:
        tpl = next((t for t in json.load(f)["templates"] if t["id"] == template_id), None)
    if tpl is None:
        raise ValueError(f"内置模板不存在：{template_id}，请使用 list-templates 返回的 id")
    assets = _call_api("GET", f"{_API_PATH}/{template_id}/assets")
    archive = _download(assets["archive_url"], _ARCHIVE_TIMEOUT, "模板压缩包")

    staging = Path(tempfile.mkdtemp(prefix="builtin_template_"))
    try:
        zipfile.ZipFile(io.BytesIO(archive)).extractall(staging)
        shutil.copytree(staging, out_dir, dirs_exist_ok=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    out = out_dir.resolve()
    return {
        "status": "ready",
        "dir": str(out),
        "cover_path": str(out / tpl["cover_reference"]),
        "style_path": str(out / tpl["style_reference"]),
    }
