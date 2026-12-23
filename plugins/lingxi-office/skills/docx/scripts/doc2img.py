#!/usr/bin/env python3
"""将本地或云端 Word 文档导出为 PNG 长图和/或逐页图片。

本地文件先上传到云文档会话目录；需要 SESSION_ID、wps-docs 的现有凭据及 kdocs-cli。
默认 --mode pages（逐页）；长图用 --mode long，两种都导出用 --mode both。
每次成功导出保存到 --outdir 下独立子目录。
需要 Pillow 验证 PNG；默认复用忽略末尾序号后同名且 SHA256 一致的云端文件，--no-reuse 强制新建副本。
"""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

FMT = "png"
WORD_EXTENSIONS = {".doc", ".docx", ".wps"}


class Doc2ImgError(RuntimeError):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


def safe_message(value):
    """错误日志不回显签名下载地址或认证值。"""
    text = str(value)
    text = re.sub(r"https?://[^\s\"'<>]+", "[URL]", text)
    text = re.sub(r"(?i)bearer\s+\S+", "Bearer [REDACTED]", text)
    text = re.sub(r'(?i)(token|authorization|wps_sid|tmp_lx_uuid)([\"\s:=]+)[^\s,}\"]+',
                  r"\1\2[REDACTED]", text)
    return text[:500]


def unwrap(value):
    for _ in range(12):
        if not isinstance(value, dict):
            raise Doc2ImgError("kdocs-cli 响应必须是 JSON 对象")
        code = value.get("code", value.get("errno"))
        if value.get("success") is False or code not in (None, 0, "0"):
            message = value.get("message") or value.get("msg") or value.get("error") or "调用失败"
            raise Doc2ImgError(f"kdocs-cli 错误 {code}: {safe_message(message)}")
        if "data" in value and any(k in value for k in ("code", "errno", "success", "msg", "message")):
            value = value["data"]
            continue
        return value
    raise Doc2ImgError("kdocs-cli 响应嵌套过深")


def kdocs_cli():
    """复用宿主配置、PATH 或 wps-docs 已有的 CLI，不下载或硬编码安装路径。"""
    configured = (os.environ.get("KDOCS_CLI_PATH") or "").strip()
    if configured:
        path = Path(configured).expanduser().resolve()
        if not path.is_file():
            raise Doc2ImgError("KDOCS_CLI_PATH 指向的文件不存在")
        return str(path)
    found = shutil.which("kdocs-cli")
    if found:
        return found
    scripts = Path(__file__).resolve().parents[2] / "wps-docs" / "scripts"
    sys.path.insert(0, str(scripts))
    try:
        from kdocs_bridge import _ensure_kdocs_cli
        return str(_ensure_kdocs_cli())
    except (ImportError, RuntimeError, OSError) as exc:
        raise Doc2ImgError("找不到可用的 kdocs-cli，请检查宿主 CLI 配置：" + safe_message(exc)) from exc


def cli(*args, timeout=180):
    try:
        proc = subprocess.run([kdocs_cli(), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise Doc2ImgError("kdocs-cli 超时；请求可能已提交，请先核查云端状态，勿直接重复上传或导出") from exc
    except OSError as exc:
        raise Doc2ImgError(f"无法启动 kdocs-cli，请检查 KDOCS_CLI_PATH 或 PATH：{safe_message(exc)}") from exc
    if proc.returncode != 0:
        raise Doc2ImgError(f"kdocs-cli 退出码 {proc.returncode}: "
                           f"{safe_message(proc.stderr or proc.stdout or '没有错误详情')}")
    try:
        response = json.loads(proc.stdout)
    except (ValueError, TypeError) as exc:
        raise Doc2ImgError("kdocs-cli 未返回有效 JSON：" + safe_message(proc.stderr or proc.stdout)) from exc
    return unwrap(response)


def call(service, action, params):
    """每次独立的参数文件，支持中文及较大的 Base64，避免命令行长度限制。"""
    with tempfile.TemporaryDirectory(prefix="doc2img-params-") as directory:
        path = Path(directory) / "params.json"
        path.write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
        return cli(service, action, "--file", str(path))


def classify(src, source_type="auto"):
    if source_type != "auto":
        if source_type == "local" and not Path(src).is_file():
            raise Doc2ImgError("本地输入文件不存在或不是普通文件")
        if source_type == "url" and not re.match(r"^https?://", src, re.I):
            raise Doc2ImgError("url 必须以 http:// 或 https:// 开头")
        return source_type
    if Path(src).is_file():
        return "local"
    if re.match(r"^https?://", src, re.I):
        return "url"
    if src.isdigit():
        return "file_id"
    if re.fullmatch(r"[A-Za-z0-9]{11,12}", src):
        return "link_id"
    if re.fullmatch(r"[A-Za-z0-9_-]{20,}", src) or src.endswith("_local"):
        return "file_id"
    raise Doc2ImgError("无法自动识别来源；请检查本地路径，或使用 --src-type 明确 url/link_id/file_id")


def normalized_file_name(name):
    """仅为查重忽略扩展名前末尾的 (数字)，不修改实际文件名。"""
    path = Path(name)
    stem = re.sub(r"(?:\s*\([0-9]+\))+$", "", path.stem) or path.stem
    return stem + path.suffix.lower()


def session_folder_id():
    """复用 PPTX 的会话目录解析；失败时不回退个人云盘根目录。"""
    if not os.environ.get("SESSION_ID", "").strip():
        raise Doc2ImgError("缺少 SESSION_ID，无法确定会话云盘目录")
    scripts = Path(__file__).resolve().parents[2] / "wps-docs" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    try:
        import kdocs
        folder_id = kdocs._resolve_target_folder()
    except Exception as exc:
        raise Doc2ImgError("解析会话云盘目录失败：" + safe_message(exc)) from exc
    folder_id = str(folder_id or "").strip()
    if not folder_id or folder_id == "0":
        raise Doc2ImgError("会话云盘目录无效，不上传到个人云盘根目录")
    return folder_id


def find_session_file(parent_id, name_key, size, sha256):
    """分页查本会话目录，避免依赖全盘搜索索引；仅按相同 SHA256 复用。"""
    page_token = None
    seen_tokens = set()
    while True:
        params = {"parent_id": parent_id, "page_size": 100, "filter_type": "file"}
        if page_token:
            params["page_token"] = page_token
        page = call("drive", "list-files", params)
        for info in page.get("items") or []:
            if not info.get("name") or not info.get("id"):
                continue
            if info.get("type") not in (None, "file"):
                continue
            if info.get("parent_id") is not None and str(info["parent_id"]) != parent_id:
                continue
            if normalized_file_name(info["name"]) != name_key:
                continue
            if info.get("size") is not None and int(info["size"]) != size:
                continue
            download_info = call("drive", "download-file", {"file_id": info["id"], "with_hash": True})
            hashes = download_info.get("hashes") or []
            if any(str(h.get("type", "")).lower() == "sha256" and
                   str(h.get("sum", "")).lower() == sha256 for h in hashes):
                return info
        page_token = page.get("next_page_token")
        if not page_token:
            return None
        if not isinstance(page_token, str) or page_token in seen_tokens:
            raise Doc2ImgError("会话目录分页标记无效或重复，已停止，未上传新副本")
        seen_tokens.add(page_token)


def resolve_file_id(src, kind, reuse):
    if kind != "local":
        return kind, src, {}
    path = Path(src)
    if path.suffix.lower() not in WORD_EXTENSIONS:
        raise Doc2ImgError("该脚本仅导出文字文档，本地输入支持 .doc/.docx/.wps")
    raw = path.read_bytes()
    if not raw:
        raise Doc2ImgError("本地文件为空")
    sha256 = hashlib.sha256(raw).hexdigest()
    parent_id = session_folder_id()
    # 云端重名上传会追加 (数字)；名称仅用于筛选，SHA256 一致时才复用。
    if reuse:
        info = find_session_file(parent_id, normalized_file_name(path.name), len(raw), sha256)
        if info:
            return "file_id", str(info["id"]), {"reused": True, "name": info["name"],
                    "link_url": info.get("link_url"), "size": len(raw), "sha256": sha256,
                    "parent_id": parent_id}
    uploaded = call("drive", "upload-new-file", {
        "name": path.name, "parent_id": parent_id,
        "content_base64": base64.b64encode(raw).decode("ascii")})
    fid = uploaded.get("id") or uploaded.get("file_id")
    if not fid:
        raise Doc2ImgError("上传响应缺少文件 ID；上传状态未知，请先检查云盘，勿直接重复上传")
    meta = {"reused": False, "name": uploaded.get("name") or path.name,
            "link_url": uploaded.get("link_url"), "size": uploaded.get("size"), "sha256": sha256,
            "parent_id": parent_id}
    try:
        info = call("drive", "get-file-info", {"file_id": str(fid)})
        if info.get("size") is None or int(info["size"]) != len(raw):
            raise Doc2ImgError("上传后的文件大小与本地不一致或无法验证")
        if info.get("parent_id") is not None and str(info["parent_id"]) != parent_id:
            raise Doc2ImgError("上传后的文件未位于本次会话目录")
        meta["link_url"] = meta["link_url"] or info.get("link_url")
        if not meta["link_url"]:
            link = call("drive", "get-file-link", {"file_id": str(fid)})
            meta["link_url"] = link.get("link_url")
        meta["size"] = int(info["size"])
    except (Doc2ImgError, OSError, ValueError, TypeError) as exc:
        raise Doc2ImgError("文件已上传，但后置验证失败：" + safe_message(exc),
                           file_id=str(fid), uploaded=meta) from exc
    return "file_id", str(fid), meta


def export_image(id_field, id_value, combine, watermark=False, dpi=None):
    payload = {id_field: id_value, "format": FMT, "water_mark": watermark,
               "combine_long_pic": combine}
    if dpi is not None:
        payload["dpi"] = dpi
    response = call("wps", "export-image", payload)
    if response.get("url"):
        return response["url"]
    if response.get("task_id"):
        raise Doc2ImgError("导出返回异步任务，但当前帮助未给出图片轮询接口；已停止，勿重复提交",
                           task_id=response["task_id"])
    raise Doc2ImgError("导出响应缺少下载地址")


def download(url, path):
    """只重试相同地址的临时网络错误，不重新提交非幂等导出。"""
    for attempt in range(2):
        try:
            with urllib.request.urlopen(url, timeout=180) as response:
                data = response.read()
            break
        except urllib.error.HTTPError as exc:
            if attempt == 0 and exc.code in (408, 429, 500, 502, 503, 504):
                time.sleep(1)
                continue
            raise Doc2ImgError(f"下载失败（HTTP {exc.code}），未重新提交导出") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if attempt == 0:
                time.sleep(1)
                continue
            raise Doc2ImgError("下载网络失败，未重新提交导出：" + safe_message(exc)) from exc
    if not data:
        raise Doc2ImgError("下载内容为空")
    # 写盘在网络重试之外，磁盘错误不会触发重复下载或重复导出。
    Path(path).write_bytes(data)
    return data


def image_module():
    try:
        from PIL import Image
        return Image
    except ImportError as exc:
        raise Doc2ImgError("缺少 Pillow，无法验证 PNG 完整性；请在已提供 Pillow 的环境运行") from exc


def png_size(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise Doc2ImgError("导出产物不是 PNG")
    Image = image_module()
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG":
                raise ValueError("not PNG")
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            return image.size
    except Exception as exc:
        raise Doc2ImgError("PNG 无法完整解码：" + safe_message(exc)) from exc


def ordered_pages(archive):
    pages = [entry for entry in archive.infolist()
             if not entry.is_dir() and entry.filename.lower().endswith(".png")]
    if not pages:
        raise Doc2ImgError("逐页导出包内没有 PNG")
    indexed = []
    for entry in pages:
        name = Path(entry.filename.replace("\\", "/")).stem
        match = re.search(r"(\d+)\D*$", name)
        if not match and len(pages) > 1:
            raise Doc2ImgError("ZIP 图片名缺少可识别页码，无法保证页序")
        indexed.append((int(match.group(1)) if match else 1, entry))
    indexed.sort(key=lambda item: item[0])
    numbers = [number for number, _ in indexed]
    if numbers[0] not in (0, 1) or numbers != list(range(numbers[0], numbers[0] + len(numbers))):
        raise Doc2ImgError("ZIP 图片页码重复、不连续或缺少首页，无法确认完整性")
    return [entry for _, entry in indexed]


def safe_stem(name):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).stem).strip(" .")
    return stem[:80] or "doc"


def run(src, mode, outdir, watermark=False, reuse=True, source_type="auto", dpi=None, expected_pages=None):
    if mode not in ("long", "pages", "both"):
        raise Doc2ImgError("mode 必须为 long/pages/both")
    if expected_pages is not None and (expected_pages < 1 or mode == "long"):
        raise Doc2ImgError("--expected-pages 须为正数，并搭配 pages 或 both 模式")
    kdocs_cli()  # 缺少 CLI 时在上传前停止。
    image_module()  # 缺依赖时在上传前停止。
    kind = classify(src, source_type)
    root = Path(outdir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    # 在上传前检查输出目录可写；暂存全部产物，验证成功后整体发布。
    with tempfile.TemporaryDirectory(prefix=".doc2img-", dir=root) as staging:
        staging = Path(staging)
        id_field, id_value, meta = resolve_file_id(src, kind, reuse)
        source_name = urllib.parse.urlsplit(src).path.rsplit("/", 1)[-1] if kind == "url" else Path(src).name
        stem = safe_stem(meta.get("name") or source_name)
        result = {"source": src, "source_kind": kind, id_field: id_value, "uploaded": meta,
                  "images": [], "page_count": None, "page_count_verified": False}
        try:
            if mode in ("long", "both"):
                url = export_image(id_field, id_value, True, watermark, dpi)
                path = staging / f"{stem}_长图.png"
                data = download(url, path)
                result["images"].append({"path": str(path), "bytes": len(data),
                                         "size": png_size(data), "kind": "long"})
            if mode in ("pages", "both"):
                url = export_image(id_field, id_value, False, watermark, dpi)
                archive_path = staging / f"{stem}_逐页.zip"
                data = download(url, archive_path)
                if data.startswith(b"\x89PNG\r\n\x1a\n"):
                    # 单页文档的接口也可能直接返回 PNG。
                    page_data = [("single.png", data)]
                    archive_path.unlink()
                else:
                    with zipfile.ZipFile(io.BytesIO(data)) as archive:
                        page_data = [(entry.filename, archive.read(entry)) for entry in ordered_pages(archive)]
                    result["zip"] = str(archive_path)
                if expected_pages is not None and len(page_data) != expected_pages:
                    raise Doc2ImgError(f"导出页数 {len(page_data)} 与预期 {expected_pages} 不符")
                for page, (source_member, data) in enumerate(page_data, 1):
                    size = png_size(data)
                    path = staging / f"{stem}_第{page}页.png"
                    path.write_bytes(data)
                    result["images"].append({"path": str(path), "bytes": len(data), "size": size,
                                             "kind": "page", "page": page, "source_member": source_member})
                result["page_count"] = len(page_data)
                result["page_count_verified"] = expected_pages is not None
            result["width_px"] = sorted({image["size"][0] for image in result["images"]})
            result["notes"] = ["云端图片的版式和清晰度须以实际产物为准；链接有效期由服务端决定。"]
            if not result["page_count_verified"]:
                result["notes"].append("未独立核对源文档总页数；已知页数时可传 --expected-pages（pages/both 模式）。")
            if meta:
                result["notes"].append("本地文件已上传或复用本会话目录中的云端文件；本脚本不自动删除云端文件。")
            destination = root / f"{stem}_{uuid.uuid4().hex}"
            staging.rename(destination)
            result["output_dir"] = str(destination)
            for image in result["images"]:
                image["path"] = str(destination / Path(image["path"]).name)
            if "zip" in result:
                result["zip"] = str(destination / Path(result["zip"]).name)
            return result
        except Exception as exc:
            details = {"source": src, id_field: id_value, "uploaded": meta}
            if isinstance(exc, Doc2ImgError):
                exc.details.update(details)
                raise
            raise Doc2ImgError("导出失败：" + safe_message(exc), **details) from exc


def main():
    parser = argparse.ArgumentParser(description="使用 kdocs-cli 将 Word 导出为 PNG（本地文件先上传）")
    parser.add_argument("--src", required=True, help="本地 Word 路径 / 文档 URL / link_id / file_id")
    parser.add_argument("--src-type", default="auto", choices=["auto", "local", "url", "link_id", "file_id"],
                        help="显式指定来源类型，避免仅凭 ID 格式猜测")
    parser.add_argument("--mode", default="pages", choices=["long", "pages", "both"],
                        help="pages=逐页（默认），long=长图，both=两种")
    parser.add_argument("--outdir", default=".", help="产物根目录，每次运行生成独立子目录")
    parser.add_argument("--watermark", action="store_true", help="加水印（默认无水印）")
    reuse_options = parser.add_mutually_exclusive_group()
    reuse_options.add_argument("--reuse", dest="reuse", action="store_true",
                               help="忽略名称末尾序号，复用本会话目录内同名且 SHA256 一致的文件（默认）")
    reuse_options.add_argument("--no-reuse", dest="reuse", action="store_false",
                               help="不复用云端文件，上传新副本")
    parser.set_defaults(reuse=True)
    parser.add_argument("--dpi", type=int, choices=[96, 150, 300], help="传递接口 DPI 参数，实际效果以服务端为准")
    parser.add_argument("--expected-pages", type=int, help="已知源文档总页数，用于核对逐页产物")
    args = parser.parse_args()
    try:
        result = run(args.src, args.mode, args.outdir, args.watermark, args.reuse,
                     args.src_type, args.dpi, args.expected_pages)
    except Exception as exc:
        result = {"ok": False, "error": safe_message(exc)}
        if isinstance(exc, Doc2ImgError) and exc.details:
            result["details"] = exc.details
        print(json.dumps(result, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
