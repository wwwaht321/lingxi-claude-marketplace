"""校验视频生成媒体参数，并把 Sandbox 本地路径上传为 URL。"""

from __future__ import annotations

import base64
import hashlib
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

try:
    from .video_api import VideoAPIClient, VideoAPIError
except ImportError:  # 兼容 video_cli.py 作为脚本直接执行。
    from video_api import VideoAPIClient, VideoAPIError


MEDIA_FIELDS = {
    "first_frame": ("image", False),
    "last_frame": ("image", False),
    "reference_images": ("image", True),
    "input_videos": ("video", True),
    "audios": ("audio", True),
}
ALLOWED_EXTENSIONS = {
    "image": {".jpeg", ".jpg", ".png", ".webp", ".bmp", ".tiff", ".tif", ".gif", ".heic", ".heif"},
    "video": {".mp4", ".mov"},
    "audio": {".mp3", ".wav"},
}
MAX_BYTES = {"image": 30 << 20, "video": 200 << 20, "audio": 15 << 20}


class MediaResolveError(ValueError):
    """可直接转换为供模型纠错的结构化错误。"""

    def __init__(self, message: str, *, field: str, path: str = "") -> None:
        super().__init__(message)
        self.field = field
        self.path = path


@dataclass(frozen=True)
class LocalMedia:
    field: str
    path: Path
    media_type: str
    content_type: str
    size: int
    checksum: str


def resolve_media_inputs(
    request: Mapping[str, Any],
    *,
    workspace_dir: Path,
    api: VideoAPIClient,
) -> dict[str, Any]:
    """先校验所有本地媒体，再上传；任一校验失败时不会创建视频任务。"""
    resolved = dict(request)
    locations = validate_media_inputs(request, workspace_dir=workspace_dir)

    uploaded: dict[tuple[str, int | None], str] = {}
    for field, index, parsed in locations:
        if isinstance(parsed, str):
            uploaded[(field, index)] = parsed
            continue
        try:
            uploaded[(field, index)] = _upload(parsed, api)
        except VideoAPIError as exc:
            raise MediaResolveError(str(exc), field=field if index is None else f"{field}[{index}]", path=str(parsed.path)) from exc

    for field, (_, is_list) in MEDIA_FIELDS.items():
        if field not in request:
            continue
        if is_list:
            values = request[field]
            resolved[field] = [uploaded[(field, index)] for index in range(len(values))]
        else:
            resolved[field] = uploaded[(field, None)]
    return resolved


def validate_media_inputs(request: Mapping[str, Any], *, workspace_dir: Path):
    """Validate every media source locally without uploading or creating a task."""
    locations: list[tuple[str, int | None, LocalMedia | str]] = []

    for field, (media_type, is_list) in MEDIA_FIELDS.items():
        value = request.get(field)
        if value is None:
            continue
        if is_list:
            if not isinstance(value, list):
                raise MediaResolveError(f"{field} 必须是数组", field=field)
            for index, item in enumerate(value):
                parsed = _parse_source(item, f"{field}[{index}]", media_type, workspace_dir)
                locations.append((field, index, parsed))
        else:
            parsed = _parse_source(value, field, media_type, workspace_dir)
            locations.append((field, None, parsed))

    return locations


def _parse_source(value: Any, field: str, media_type: str, workspace_dir: Path) -> LocalMedia | str:
    if not isinstance(value, dict):
        raise MediaResolveError(f"{field} 必须是包含 type 与 path/url 的对象", field=field)
    source_type = value.get("type")
    if source_type not in ("path", "url"):
        raise MediaResolveError(f"{field}.type 只能是 path 或 url", field=f"{field}.type")
    allowed_keys = {"type", source_type}
    unknown = sorted(set(value) - allowed_keys)
    if unknown:
        raise MediaResolveError(f"{field} 包含不支持的字段：{', '.join(unknown)}", field=field)
    raw = value.get(source_type)
    if not isinstance(raw, str) or not raw.strip():
        raise MediaResolveError(f"{field}.{source_type} 不能为空", field=f"{field}.{source_type}")
    raw = raw.strip()
    if source_type == "url":
        _validate_url(raw, field)
        return raw
    return _validate_local(Path(raw), field, media_type, workspace_dir)


def _validate_url(raw: str, field: str) -> None:
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise MediaResolveError(f"{field}.url 必须是有效的 http(s) URL", field=f"{field}.url")


def _validate_local(path: Path, field: str, media_type: str, workspace_dir: Path) -> LocalMedia:
    workspace = workspace_dir.expanduser().resolve()
    candidate = path.expanduser()
    if not candidate.is_absolute():
        candidate = workspace / candidate
    try:
        candidate = candidate.resolve(strict=True)
        candidate.relative_to(workspace)
    except FileNotFoundError as exc:
        raise MediaResolveError("本地素材不存在", field=field, path=str(candidate)) from exc
    except ValueError as exc:
        raise MediaResolveError("本地素材必须位于 WORKSPACE_DIR 内", field=field, path=str(candidate)) from exc
    if not candidate.is_file():
        raise MediaResolveError("本地素材不是普通文件", field=field, path=str(candidate))
    try:
        size = candidate.stat().st_size
        with candidate.open("rb") as stream:
            head = stream.read(32)
    except OSError as exc:
        raise MediaResolveError(f"无法读取本地素材：{exc}", field=field, path=str(candidate)) from exc
    if size <= 0:
        raise MediaResolveError("本地素材不能为空文件", field=field, path=str(candidate))
    if size > MAX_BYTES[media_type]:
        limit = MAX_BYTES[media_type] >> 20
        raise MediaResolveError(f"本地素材超过 {limit} MB 大小限制", field=field, path=str(candidate))
    extension = candidate.suffix.lower()
    if extension not in ALLOWED_EXTENSIONS[media_type]:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS[media_type]))
        raise MediaResolveError(f"不支持的{_media_label(media_type)}格式；允许：{allowed}", field=field, path=str(candidate))
    if not _header_matches(head, extension, media_type):
        raise MediaResolveError(
            "文件内容与扩展名不匹配或文件头无效（常见原因：生图后端返回 JPEG 数据被存成 .png）。"
            "修复：python scripts/ensure_png.py --path <该文件>（自动重编码为真 PNG 后重试提交）",
            field=field, path=str(candidate))
    checksum = _sha256_base64url(candidate)
    content_type = mimetypes.guess_type(candidate.name)[0] or _default_content_type(extension)
    return LocalMedia(field, candidate, media_type, content_type, size, checksum)


def _upload(media: LocalMedia, api: VideoAPIClient) -> str:
    request = {
        "name": media.path.name,
        "size": media.size,
        "content_type": media.content_type,
        "checksum": {"algorithm": "sha256", "value": media.checksum, "encoding": "base64url"},
    }
    prepared = api.prepare_upload(request)
    if prepared.get("uploaded") is True:
        return _file_url(prepared, "文件已存在，但 Server 未返回可用 URL")
    upload = prepared.get("upload")
    if not isinstance(upload, dict) or not isinstance(upload.get("url"), str):
        raise VideoAPIError("文件上传准备接口未返回有效的预签名地址")
    api.put_file(
        url=upload["url"],
        method=str(upload.get("method") or "PUT"),
        headers=upload.get("headers") if isinstance(upload.get("headers"), dict) else {},
        path=media.path,
    )
    completed = api.complete_upload(request)
    return _file_url(completed, "文件上传完成，但 Server 未返回可用 URL")


def _file_url(payload: Mapping[str, Any], message: str) -> str:
    file_data = payload.get("file")
    if isinstance(file_data, dict):
        value = file_data.get("url")
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise VideoAPIError(message)


def _sha256_base64url(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return base64.urlsafe_b64encode(digest.digest()).decode("ascii").rstrip("=")


def _header_matches(head: bytes, extension: str, media_type: str) -> bool:
    if media_type == "image":
        checks = {
            ".jpeg": head.startswith(b"\xff\xd8\xff"),
            ".jpg": head.startswith(b"\xff\xd8\xff"),
            ".png": head.startswith(b"\x89PNG\r\n\x1a\n"),
            ".gif": head.startswith((b"GIF87a", b"GIF89a")),
            ".webp": head.startswith(b"RIFF") and head[8:12] == b"WEBP",
            ".bmp": head.startswith(b"BM"),
            ".tiff": head.startswith((b"II*\x00", b"MM\x00*")),
            ".tif": head.startswith((b"II*\x00", b"MM\x00*")),
            ".heic": len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] in {b"heic", b"heix", b"hevc", b"hevx", b"mif1"},
            ".heif": len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] in {b"heic", b"heix", b"hevc", b"hevx", b"mif1"},
        }
        return checks.get(extension, False)
    if media_type == "video":
        return len(head) >= 12 and head[4:8] == b"ftyp"
    if extension == ".wav":
        return head.startswith(b"RIFF") and head[8:12] == b"WAVE"
    return head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)


def _default_content_type(extension: str) -> str:
    return {
        ".heic": "image/heic",
        ".heif": "image/heif",
        ".mov": "video/quicktime",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
    }.get(extension, "application/octet-stream")


def _media_label(media_type: str) -> str:
    return {"image": "图片", "video": "视频", "audio": "音频"}[media_type]
