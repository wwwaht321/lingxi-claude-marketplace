"""Session deliveries and downloads through the existing Lingxi file API."""

import base64
import binascii
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from urllib.parse import quote, urlsplit
from urllib.request import url2pathname

from lingxi_http import CLIError, api_base, json_object, json_output, request, session_cookie


LOCAL_TYPES = frozenset({
    "cowork_client", "cowork_client_project", "cowork_timer_client",
    "cowork_timer_client_project", "cowork_mobile_remote", "cowork_device_task",
    "cowork_im_client",
})
WORKSPACE_REF = "sandbox:///home/lingxi/workspace/"
DEVICE_LABELS = {"local": "本机", "different_device": "其他设备", "unknown": "未确认"}
ARTIFACT_LABELS = {
    "kdocs": "云文档", "image": "生成图片", "cloud_file": "云端沙箱文件", "local_file": "本地文件",
}


def device_access(session):
    if session.get("session_type") not in LOCAL_TYPES:
        return None
    owner = str(session.get("device_id") or "").strip()
    current = os.getenv("LINGXI_CURRENT_DEVICE_ID", "").strip()
    if not owner or not current:
        return "unknown"
    return "local" if owner == current else "different_device"


def _url(value):
    try:
        return urlsplit(value)
    except ValueError:
        return None


def _https(url):
    return url and url.scheme == "https" and url.hostname and not (url.username or url.password)


def _encode(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _valid_workspace_path(path):
    return (
        bool(path) and not any(ord(char) < 32 or char == "\\" for char in path)
        and all(part not in ("", ".", "..") for part in path.split("/"))
    )


def _download_id(session_id, relative_path):
    return "f_" + _encode(json.dumps([session_id, relative_path], ensure_ascii=False).encode("utf-8"))


def _workspace_path_from_id(session_id, artifact_id):
    if not re.fullmatch(r"f_[A-Za-z0-9_-]{1,6000}", artifact_id):
        raise CLIError(2, "需要有效的下载 ID")
    token = artifact_id[2:]
    try:
        owner, path = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
    except (ValueError, TypeError, binascii.Error):
        raise CLIError(2, "需要有效的下载 ID") from None
    if owner != session_id or not isinstance(path, str) or not _valid_workspace_path(path):
        raise CLIError(2, "下载 ID 与会话不匹配或已失效")
    return path


def _local_file(name, url, device):
    item = {"name": name, "kind": "local_file", "access": "unavailable"}
    if device != "local":
        return dict(item, reason=device or "unknown")
    if url.netloc not in ("", "localhost") or not url.path:
        return dict(item, reason="unreadable")
    path = Path(url2pathname(url.path))
    try:
        if path.is_absolute() and path.is_file() and os.access(path, os.R_OK):
            return dict(item, access="local", path=str(path))
    except OSError:
        pass
    return dict(item, reason="unreadable")


def _artifact(session_id, device, name, ref, *, image=False):
    if not isinstance(ref, str) or not ref:
        return None
    parsed = _url(ref)
    if parsed is None:
        return None
    basename = PurePosixPath(parsed.path.replace("\\", "/")).name
    name = name if isinstance(name, str) and name.strip() else (basename or "生成图片")
    name = " ".join(name.split())
    if _https(parsed):
        host = parsed.hostname.lower()
        if host == "kdocs.cn" or host.endswith(".kdocs.cn"):
            return {"name": name, "kind": "kdocs", "url": ref}
        if image:
            return {"name": name, "kind": "image", "url": ref}
    if device is None and ref.startswith(WORKSPACE_REF):
        relative_path = ref[len(WORKSPACE_REF):]
        if _valid_workspace_path(relative_path):
            return {"name": name, "kind": "cloud_file", "id": _download_id(session_id, relative_path), "access": "download"}
    if device is not None and parsed.scheme == "file":
        return _local_file(name, parsed, device)
    return None


def add_deliveries(groups, session_id, device):
    for group in groups:
        items, seen = [], set()
        for event in group["events"]:
            data = event.get("data")
            if event.get("event") != "component.end" or not isinstance(data, dict):
                continue
            full = data.get("full_content")
            if not isinstance(full, dict):
                continue
            component = data.get("type")
            if component == "c_present_files":
                candidates = full.get("items")
            elif component == "c_image_item":
                candidates = [full]
            else:
                continue
            if not isinstance(candidates, list):
                continue
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                ref = candidate.get("ref") or candidate.get("path") or candidate.get("url")
                item = _artifact(session_id, device, candidate.get("name"), ref, image=component == "c_image_item")
                if item and ref not in seen:
                    seen.add(ref)
                    items.append(item)
        group["artifacts"] = items


def print_deliveries(groups):
    print("\n交付记录")
    rows = [(number, item) for number, group in enumerate(groups, 1) for item in group["artifacts"]]
    if not rows:
        print("这次读到的对话中没有交付记录。")
        return
    for kind, label in ARTIFACT_LABELS.items():
        selected = [(number, item) for number, item in rows if item["kind"] == kind]
        if not selected:
            continue
        print(f"\n{label}")
        if any(item.get("reason") == "different_device" for _, item in selected):
            print("当前设备可查看这些文件的交付记录。需要打开文件时，请回到原设备。")
        elif any(item.get("reason") == "unknown" for _, item in selected):
            print("设备归属未确认。这里显示已记录的文件名。")
        for number, item in selected:
            suffix = f"（第 {number} 轮）" if len(groups) > 1 else ""
            print(f"- {item['name']}{suffix}")
            if "url" in item:
                url_label = "文档链接" if kind == "kdocs" else "图片链接"
                print(f"  {url_label}：{item['url']}")
            if "id" in item:
                print(f"  下载 ID：{item['id']}")
            if "path" in item:
                print(f"  路径：{item['path']}")
            if item.get("reason") == "unreadable":
                print("  文件已移动、删除或当前不可读。")


def download(args):
    session_id = args.session_id.strip()
    if not session_id or session_id in (".", ".."):
        raise CLIError(2, "需要有效的会话 ID")
    relative_path = _workspace_path_from_id(session_id, args.id)
    endpoint = f"/api/aioffice/v1/cowork/sessions/{quote(session_id, safe='')}/files/{_encode(relative_path.encode('utf-8'))}"
    headers = {"X-Client-Type": "lingxi_claw", "Cookie": session_cookie()}
    result = json_object(request(api_base() + endpoint, headers=headers))
    data = result.get("data")
    if (result.get("v7code") or result.get("code", 0)) != 0 or not isinstance(data, dict):
        raise CLIError(5, "无法取得下载链接，文件可能已移走或不可访问")
    url = data.get("url")
    if not isinstance(url, str) or not _https(_url(url)):
        raise CLIError(5, "服务没有返回有效的下载链接")
    content = request(url, timeout=60)
    name = PurePosixPath(relative_path).name
    # The random suffix preserves existing files, including when a download is retried.
    safe_name = re.sub(r'[^\w.-]', "_", PurePosixPath(name).stem).strip(".")[:80] or "artifact"
    extension = re.sub(r'[^\w.]', "_", PurePosixPath(name).suffix)[:24]
    with tempfile.NamedTemporaryFile(prefix=safe_name + "-", suffix=extension, dir=Path.cwd(), delete=False) as stream:
        saved = Path(stream.name)
        try:
            stream.write(content)
        except OSError:
            stream.close()
            saved.unlink(missing_ok=True)
            raise
    if args.json:
        json_output({"name": name, "path": str(saved)})
    else:
        print(f"已下载：{saved}")
